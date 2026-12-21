"""
Servidor web de "Carga de Maletas".
  - Cada docente entra con su cuenta Google institucional.
  - Sube el PDF de su maleta; el servidor lo lee (OCR) y lo analiza (IA).
  - Devuelve las tareas y rubricas en JSON; la EXTENSION de Chrome las aplica en el
    Moodle del docente usando la sesion del propio docente (el servidor nunca ve
    contrasenas ni cookies de Moodle).
"""
import collections
import json
import os
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from functools import wraps

from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, request, session, url_for

load_dotenv()

# ------------------------------------------------------------------
# Configuracion (variables de entorno)
# ------------------------------------------------------------------
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
MOODLE_URL = os.getenv("MOODLE_URL", "https://malestasupds.milaulas.com").rstrip("/")

SECRET_KEY = os.getenv("SECRET_KEY", "")
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
# Dominios de correo permitidos, separados por coma (ej: upds.edu.bo)
ALLOWED_DOMAINS = [d.strip().lower().lstrip("@") for d in os.getenv("ALLOWED_DOMAINS", "").split(",") if d.strip()]
# Correos del administrador (ven el panel /admin), separados por coma
ADMIN_EMAILS = {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()}
# SOLO para pruebas locales: salta el login de Google
AUTH_DISABLED = os.getenv("AUTH_DISABLED", "0") == "1"

MAX_PDF_MB = int(os.getenv("MAX_PDF_MB", "30"))
MAX_TRABAJOS_POR_HORA = int(os.getenv("MAX_TRABAJOS_POR_HORA", "8"))
OCR_SIMULTANEOS = int(os.getenv("OCR_SIMULTANEOS", "1"))      # PDFs leidos a la vez (memoria)
CONSERVAR_RESULTADO_MIN = int(os.getenv("CONSERVAR_RESULTADO_MIN", "120"))

if not AUTH_DISABLED:
    faltan = [n for n, v in [("SECRET_KEY", SECRET_KEY), ("GOOGLE_CLIENT_ID", GOOGLE_CLIENT_ID),
                             ("GOOGLE_CLIENT_SECRET", GOOGLE_CLIENT_SECRET), ("ALLOWED_DOMAINS", ALLOWED_DOMAINS)] if not v]
    if faltan:
        raise SystemExit(f"Faltan variables de entorno: {', '.join(faltan)} (o usa AUTH_DISABLED=1 solo para pruebas).")

app = Flask(__name__)
app.secret_key = SECRET_KEY or "solo-pruebas"
app.config.update(
    MAX_CONTENT_LENGTH=MAX_PDF_MB * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=not AUTH_DISABLED,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=60 * 60 * 12,
)
# Render esta detras de un proxy HTTPS
from werkzeug.middleware.proxy_fix import ProxyFix  # noqa: E402
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

oauth = None
if not AUTH_DISABLED:
    from authlib.integrations.flask_client import OAuth
    oauth = OAuth(app)
    oauth.register(
        name="google",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )

# ------------------------------------------------------------------
# Estado de trabajos (en memoria; se pierde al reiniciar, no importa)
# ------------------------------------------------------------------
TRABAJOS = {}
HISTORIAL = collections.deque(maxlen=300)        # lo que ve el administrador
CANDADO = threading.Lock()
SEMAFORO_OCR = threading.Semaphore(OCR_SIMULTANEOS)


def ahora():
    return datetime.now(timezone.utc)


def actualizar(job_id, **campos):
    with CANDADO:
        if job_id in TRABAJOS:
            TRABAJOS[job_id].update(campos)


def registrar(job_id, texto):
    print(f"[{job_id}] {texto}", flush=True)
    with CANDADO:
        if job_id in TRABAJOS:
            log = TRABAJOS[job_id]["log"]
            log.append(texto)
            del log[:-150]


def limpiar_viejos():
    """Borra resultados antiguos para no acumular memoria."""
    limite = time.time() - CONSERVAR_RESULTADO_MIN * 60
    with CANDADO:
        for jid in [j for j, t in TRABAJOS.items() if t["creado"] < limite and t["estado"] != "procesando"]:
            del TRABAJOS[jid]


# ------------------------------------------------------------------
# Acceso
# ------------------------------------------------------------------
def usuario_actual():
    if AUTH_DISABLED:
        return {"email": "prueba@local", "nombre": "Usuario de prueba"}
    return session.get("usuario")


def es_admin(u):
    return bool(u) and (AUTH_DISABLED or u["email"].lower() in ADMIN_EMAILS)


def requiere_login(f):
    @wraps(f)
    def envuelto(*a, **k):
        if not usuario_actual():
            if request.path.startswith("/api/"):
                return jsonify({"error": "Sesion vencida. Vuelve a iniciar sesion."}), 401
            return redirect(url_for("login"))
        return f(*a, **k)
    return envuelto


def requiere_admin(f):
    @wraps(f)
    def envuelto(*a, **k):
        u = usuario_actual()
        if not es_admin(u):
            return ("Solo para el administrador.", 403)
        return f(*a, **k)
    return envuelto


@app.route("/login")
def login():
    if AUTH_DISABLED:
        return redirect(url_for("index"))
    if usuario_actual():
        return redirect(url_for("index"))
    return render_template("login.html", dominios=ALLOWED_DOMAINS, error=request.args.get("error", ""))


@app.route("/login/google")
def login_google():
    if AUTH_DISABLED:
        return redirect(url_for("index"))
    redirect_uri = url_for("auth_callback", _external=True)
    # 'hd' solo sugiere la cuenta institucional; la validacion real se hace abajo
    extra = {"hd": ALLOWED_DOMAINS[0], "prompt": "select_account"} if len(ALLOWED_DOMAINS) == 1 else {"prompt": "select_account"}
    return oauth.google.authorize_redirect(redirect_uri, **extra)


@app.route("/auth/callback")
def auth_callback():
    try:
        token = oauth.google.authorize_access_token()
        info = token.get("userinfo") or oauth.google.userinfo()
    except Exception as e:
        return redirect(url_for("login", error=f"No se pudo iniciar sesion: {e}"))
    email = (info.get("email") or "").lower()
    dominio = email.rsplit("@", 1)[-1] if "@" in email else ""
    if not info.get("email_verified") or dominio not in ALLOWED_DOMAINS:
        HISTORIAL.appendleft({"hora": ahora().isoformat(timespec="seconds"), "usuario": email or "?",
                              "archivo": "-", "estado": "acceso denegado", "detalle": "dominio no permitido", "segundos": 0})
        return redirect(url_for("login", error=f"La cuenta {email} no pertenece a la universidad."))
    session.permanent = True
    session["usuario"] = {"email": email, "nombre": info.get("name") or email}
    return redirect(url_for("index"))


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/salud")
def salud():
    return "ok"


# ------------------------------------------------------------------
# Paginas
# ------------------------------------------------------------------
@app.route("/")
@requiere_login
def index():
    u = usuario_actual()
    return render_template("index.html", usuario=u, admin=es_admin(u), moodle_url=MOODLE_URL)


@app.route("/admin")
@requiere_admin
def admin():
    return render_template("admin.html", usuario=usuario_actual())


@app.route("/api/admin/historial")
@requiere_admin
def api_admin_historial():
    with CANDADO:
        activos = [{"id": j, "usuario": t["usuario"], "archivo": t["archivo"], "estado": t["estado"],
                    "mensaje": t["mensaje"], "progreso": t["progreso"], "log": t["log"][-25:]}
                   for j, t in TRABAJOS.items()]
    return jsonify({"historial": list(HISTORIAL), "trabajos": activos})


# ------------------------------------------------------------------
# API: convertir el PDF
# ------------------------------------------------------------------
def ejecutar_trabajo(job_id, ruta_pdf, usuario, archivo):
    inicio = time.time()
    detalle = ""
    estado_final = "error"
    try:
        from groq import Groq
        from procesar import procesar_pdf

        if not GROQ_API_KEY:
            raise ValueError("El servidor no tiene configurada la clave de Groq. Avisa al administrador.")
        actualizar(job_id, mensaje="En cola... (se lee un PDF a la vez)", progreso=1)
        with SEMAFORO_OCR:
            client = Groq(api_key=GROQ_API_KEY)
            tareas, avisos, _texto = procesar_pdf(
                ruta_pdf, client, GROQ_MODEL,
                avance=lambda n, total: (
                    actualizar(job_id, mensaje=f"Leyendo la pagina {n} de {total}...",
                               progreso=3 + int(20 * (n - 1) / total)),
                    registrar(job_id, f"Leyendo pagina {n}/{total}..."))[0],
                estado=lambda m, p: actualizar(job_id, mensaje=m, progreso=p),
                log=lambda t: registrar(job_id, t),
            )
        actualizar(job_id, estado="listo", mensaje="Listo. Revisa las actividades y envialas a tu Moodle.",
                   progreso=100, tareas=tareas, avisos=avisos)
        estado_final, detalle = "ok", f"{len(tareas)} actividades"
    except Exception as e:
        registrar(job_id, f"ERROR: {e}")
        actualizar(job_id, estado="error", mensaje=str(e))
        detalle = str(e)[:300]
    finally:
        try:
            os.remove(ruta_pdf)                       # el PDF no se conserva
        except OSError:
            pass
        HISTORIAL.appendleft({"hora": ahora().isoformat(timespec="seconds"), "usuario": usuario, "archivo": archivo,
                              "estado": estado_final, "detalle": detalle, "segundos": round(time.time() - inicio)})


@app.route("/api/convertir", methods=["POST"])
@requiere_login
def api_convertir():
    limpiar_viejos()
    u = usuario_actual()
    archivo = request.files.get("pdf_file")
    if not archivo or not archivo.filename:
        return jsonify({"error": "No se selecciono ningun archivo PDF."}), 400
    if not archivo.filename.lower().endswith(".pdf"):
        return jsonify({"error": "El archivo debe ser un PDF."}), 400

    with CANDADO:
        propios = [t for t in TRABAJOS.values() if t["usuario"] == u["email"]]
        if any(t["estado"] == "procesando" for t in propios):
            return jsonify({"error": "Ya tienes un PDF en proceso. Espera a que termine."}), 409
        ultima_hora = [t for t in propios if t["creado"] > time.time() - 3600]
        if len(ultima_hora) >= MAX_TRABAJOS_POR_HORA and not es_admin(u):
            return jsonify({"error": f"Limite de {MAX_TRABAJOS_POR_HORA} PDFs por hora. Intenta mas tarde."}), 429
        job_id = uuid.uuid4().hex[:10]
        TRABAJOS[job_id] = {"usuario": u["email"], "archivo": archivo.filename[:80], "estado": "procesando",
                            "mensaje": "Subiendo...", "progreso": 0, "log": [], "creado": time.time()}

    # PDF a un archivo temporal que se borra al terminar
    fd, ruta_pdf = tempfile.mkstemp(suffix=".pdf", prefix="maleta_")
    os.close(fd)
    archivo.save(ruta_pdf)
    threading.Thread(target=ejecutar_trabajo, args=(job_id, ruta_pdf, u["email"], archivo.filename[:80]),
                     daemon=True).start()
    return jsonify({"job_id": job_id}), 202


def _trabajo_propio(job_id):
    u = usuario_actual()
    t = TRABAJOS.get(job_id)
    if not t or (t["usuario"] != u["email"] and not es_admin(u)):
        return None
    return t


@app.route("/api/estado/<job_id>")
@requiere_login
def api_estado(job_id):
    with CANDADO:
        t = _trabajo_propio(job_id)
        if not t:
            return jsonify({"estado": "error", "mensaje": "Trabajo no encontrado (el servidor pudo reiniciarse). Vuelve a subir el PDF."}), 404
        return jsonify({"estado": t["estado"], "mensaje": t["mensaje"], "progreso": t["progreso"],
                        "avisos": t.get("avisos", []), "log": t["log"][-30:]})


@app.route("/api/resultado/<job_id>")
@requiere_login
def api_resultado(job_id):
    with CANDADO:
        t = _trabajo_propio(job_id)
        if not t or t["estado"] != "listo":
            return jsonify({"error": "Resultado no disponible."}), 404
        return jsonify({"tareas": t["tareas"], "avisos": t.get("avisos", [])})


# ------------------------------------------------------------------
# Extension de Chrome (se arma al vuelo con la direccion de este servidor)
# ------------------------------------------------------------------
EXT_DIR = os.getenv("EXT_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "extension_src")


@app.route("/extension.zip")
@requiere_login
def extension_zip():
    import io
    import zipfile
    from flask import send_file

    servidor = request.host_url.rstrip("/")
    reemplazos = {"__SERVIDOR__": servidor, "__MOODLE__": MOODLE_URL}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for nombre in sorted(os.listdir(EXT_DIR)):
            ruta = os.path.join(EXT_DIR, nombre)
            if not os.path.isfile(ruta):
                continue
            with open(ruta, "rb") as f:
                datos = f.read()
            if nombre == "manifest.json":
                texto = datos.decode("utf-8")
                for k, v in reemplazos.items():
                    texto = texto.replace(k, v)
                datos = texto.encode("utf-8")
            z.writestr("carga-maletas-upds/" + nombre, datos)
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name="carga-maletas-upds.zip")


@app.route("/instalar-extension")
@requiere_login
def instalar_extension():
    return render_template("instalar.html", usuario=usuario_actual())


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=False, threaded=True)
