import html
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from groq import Groq

# ==========================================
# 1. CONFIGURACION GENERAL
# ==========================================

load_dotenv()

app = Flask(__name__, template_folder='.')
app.config['MAX_CONTENT_LENGTH'] = 30 * 1024 * 1024  # PDF de maximo 30 MB

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")

if not GROQ_API_KEY:
    raise ValueError("ERROR: No se encontro GROQ_API_KEY en el archivo .env")

DIRECTORIO = os.path.dirname(os.path.abspath(__file__))
RUTA_ROBOT = os.path.join(DIRECTORIO, "editar_tareas_completo.py")
CARPETA_TRABAJOS = os.path.join(DIRECTORIO, "trabajos")
os.makedirs(CARPETA_TRABAJOS, exist_ok=True)

# Estado de los trabajos en segundo plano
TRABAJOS = {}
CANDADO = threading.Lock()


def actualizar(job_id, **campos):
    with CANDADO:
        TRABAJOS[job_id].update(campos)


def registrar(job_id, texto):
    print(texto, flush=True)
    with CANDADO:
        log = TRABAJOS[job_id]["log"]
        log.append(texto)
        del log[:-200]  # solo las ultimas 200 lineas


# ==========================================
# 2. PAGINA PRINCIPAL Y ESTADO
# ==========================================

@app.route('/')
def index():
    return render_template('index.html')


@app.route('/estado/<job_id>')
def estado(job_id):
    with CANDADO:
        trabajo = TRABAJOS.get(job_id)
        if not trabajo:
            return jsonify({
                "estado": "error",
                "mensaje": "Trabajo no encontrado (el servidor se reinicio?).",
                "log": []
            }), 404
        return jsonify({
            "estado": trabajo["estado"],
            "mensaje": trabajo["mensaje"],
            "aviso": trabajo.get("aviso", ""),
            "progreso": trabajo["progreso"],
            "log": trabajo["log"][-40:]
        })


# ==========================================
# 3. LEER EL PDF (OCR local, sin IA)
# ==========================================

def extraer_texto(ruta_pdf, job_id):
    """Convierte el PDF a texto. Las tablas de rubricas se leen celda por celda."""
    try:
        from lector_pdf import leer_maleta
    except ImportError as e:
        raise ValueError(
            f"Falta instalar una libreria para leer el PDF ({e}). "
            "Ejecuta: pip install pymupdf pytesseract pillow"
        )

    def avance(n, total):
        actualizar(job_id, mensaje=f"Leyendo la pagina {n} de {total}...",
                   progreso=3 + int(20 * (n - 1) / total))
        registrar(job_id, f"Leyendo pagina {n}/{total}...")

    try:
        return leer_maleta(ruta_pdf, avance)
    except RuntimeError as e:
        raise ValueError(str(e))


# Marcas que escribe lector_pdf.py en el texto
PATRON_FICHA = re.compile(r"===\s*ACTIVIDAD\s+(\d{1,2})\s*===")
PATRON_FIN = re.compile(r"===\s*FIN DE FICHAS\s*===")


RE_INDICADOR = re.compile(r"^\s*INDICADOR\s+(\d+):")
RE_FICHAS = re.compile(r"Fichas\s+gu[ií]a", re.IGNORECASE)


def _dividir_por_rubricas(texto):
    """Respaldo: cada rubrica (INDICADOR 1..3) cierra una actividad; su ficha es el texto
    que hay entre el final de la rubrica anterior y el final de esta."""
    lineas = texto.splitlines()
    grupos, actual, previo = [], [], None
    for i, l in enumerate(lineas):
        m = RE_INDICADOR.match(l)
        if not m:
            continue
        if m.group(1) == "1" and previo not in (None, "1"):
            grupos.append(actual)
            actual = []
        actual.append(i)
        previo = m.group(1)
    if actual:
        grupos.append(actual)
    if not grupos:
        return []

    # inicio de la ficha 1: el encabezado "Fichas guia" mas cercano antes de la 1a rubrica
    inicio = 0
    for i in range(grupos[0][0], -1, -1):
        if RE_FICHAS.search(lineas[i]):
            inicio = i + 1
            break
    else:
        inicio = max(0, grupos[0][0] - 150)

    fichas = []
    for n, g in enumerate(grupos, start=1):
        fin = g[-1] + 1
        fichas.append((n, "\n".join(lineas[inicio:fin])))
        inicio = fin
    return fichas


def dividir_actividades(texto):
    """Devuelve [(numero, texto_de_la_ficha), ...]. Lista vacia si no se detecta."""
    marcas = list(PATRON_FICHA.finditer(texto))
    fichas = []
    for i, m in enumerate(marcas):
        fin = marcas[i + 1].start() if i + 1 < len(marcas) else len(texto)
        trozo = texto[m.end():fin]
        corte = PATRON_FIN.search(trozo)
        if corte:
            trozo = trozo[:corte.start()]
        fichas.append((int(m.group(1)), trozo))
    # Si no hay marcas (o no coinciden con las rubricas), se divide por las propias rubricas
    por_rubrica = _dividir_por_rubricas(texto)
    if not fichas or (por_rubrica and len(por_rubrica) != len(fichas)):
        return por_rubrica
    return fichas


def puntajes_de_tablas(texto, cantidad):
    """Lee el puntaje de cada actividad de las tablas 'Secuencia didactica' y 'Matriz
    consolidada' (lineas que empiezan con el numero de actividad y terminan en un numero)."""
    encontrados = {}
    for linea in texto.splitlines():
        m = re.match(r"^\s*([1-9]\d?)\s+\S.*?\s(\d{1,3})\s*$", linea)
        if m and 1 <= int(m.group(1)) <= cantidad and 1 <= int(m.group(2)) <= 100:
            encontrados[int(m.group(1))] = int(m.group(2))
    faltan = [n for n in range(1, cantidad + 1) if n not in encontrados]
    if len(faltan) == 1:                        # el total de la maleta es 100
        resto = 100 - sum(encontrados.values())
        if 1 <= resto <= 100:
            encontrados[faltan[0]] = resto
    return encontrados


# Linea de rubrica: INDICADOR 1: <nombre> | <nivel> (<puntos> puntos): <descriptor>
RE_LINEA_RUBRICA = re.compile(r"^INDICADOR\s+(\d+):\s*(.*?)\s*\|\s*(.*?)\s*\((.*?)\s*puntos\):\s*(.*)$")


def separar_rubrica(trozo):
    """Separa la rubrica (ya leida celda por celda) del resto del texto de la ficha."""
    otras, indicadores, orden = [], {}, []
    for linea in trozo.splitlines():
        m = RE_LINEA_RUBRICA.match(linea.strip())
        if not m:
            otras.append(linea)
            continue
        num, nombre, _nivel, puntos, desc = m.groups()
        if num not in indicadores:
            indicadores[num] = {"titulo": nombre.strip(), "niveles": []}
            orden.append(num)
        # Al final de algunos descriptores el OCR deja ruido tras un doble espacio ("  AAA PUNTAJE")
        desc = re.split(r"\s{2,}", desc.strip())[0].strip()
        indicadores[num]["niveles"].append({"desc": desc, "puntos": puntos.strip()})
    return "\n".join(otras), [indicadores[n] for n in orden]


# ==========================================
# 4. LLAMADAS A LA IA (solo para los datos de la ficha)
# ==========================================

ESTRUCTURA_FICHA = """{
  "titulo": "Titulo completo de la actividad",
  "puntaje": "15",
  "objetivo": "Objetivo de la actividad",
  "consigna": "Consigna original",
  "instrucciones": ["Instruccion 1", "Instruccion 2"],
  "producto": "Producto / evidencia",
  "formato_entrega": "Formato de entrega"
}"""

REGLAS = """REGLAS:
- El texto viene de un OCR y puede tener errores pequenos o texto suelto (ruido): ignoralo.
- Copia los textos tal como aparecen en el documento (corrigiendo solo errores evidentes de OCR).
- "puntaje" es el numero de puntos de la actividad (aparece junto a "PUNTAJE", ej. 15).
- No incluyas rubricas ni indicadores.
- Si un dato no aparece, usa una cadena vacia.
- Responde SOLO con un objeto JSON valido, sin Markdown ni explicaciones."""


def extraer_json(texto):
    limpio = re.sub(r"```(?:json)?", "", texto, flags=re.IGNORECASE).strip()
    ini, fin = limpio.find("{"), limpio.rfind("}")
    if ini == -1 or fin == -1:
        raise ValueError("La IA no devolvio un JSON.")
    return json.loads(limpio[ini:fin + 1])


def llamar_groq(client, prompt, job_id):
    ultimo_error = None
    for intento, con_formato in enumerate([True, False, False]):
        try:
            args = dict(
                model=GROQ_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_completion_tokens=3000,
            )
            if con_formato:
                args["response_format"] = {"type": "json_object"}
            r = client.chat.completions.create(**args)
            contenido = r.choices[0].message.content
            if not contenido:
                raise ValueError("La IA devolvio una respuesta vacia.")
            return extraer_json(contenido)
        except Exception as e:
            ultimo_error = e
            registrar(job_id, f"Intento {intento + 1} fallido: {e}")
            time.sleep(5 * (intento + 1))
    raise ValueError(f"La IA no pudo procesar el documento: {ultimo_error}")


def texto_secuencia(texto):
    """Tabla 'Secuencia didactica' (lista de actividades con sus titulos limpios), si existe."""
    m = re.search(r"Secuencia did[aá]ctica", texto, re.IGNORECASE)
    if not m:
        return ""
    fin = RE_FICHAS.search(texto, m.end())
    return texto[m.end(): fin.start() if fin else m.end() + 2500][:3000]


def analizar_ficha(client, numero, texto, job_id, secuencia=""):
    referencia = ""
    if secuencia:
        referencia = f"""
LISTA DE ACTIVIDADES DE LA MALETA (OCR; usala solo para confirmar el TITULO de la
actividad numero {numero} si el titulo de la ficha esta ilegible o incompleto):
{secuencia}
"""
    prompt = f"""Eres un asistente experto en educacion universitaria.
Del siguiente texto de la ACTIVIDAD {numero} de una maleta didactica, extrae los datos
y devuelve un objeto JSON con esta estructura:

{ESTRUCTURA_FICHA}

{REGLAS}
{referencia}
TEXTO DE LA ACTIVIDAD {numero}:
{texto}
"""
    return llamar_groq(client, prompt, job_id)


# ==========================================
# 5. CONSTRUIR Y VALIDAR TAREAS
# ==========================================

def numero_limpio(valor, contexto):
    texto = str(valor).strip().replace(",", ".")
    try:
        n = float(texto)
    except ValueError:
        raise ValueError(f"{contexto}: '{valor}' no es un numero.")
    return str(int(n)) if n == int(n) else str(n)


def construir_descripcion(d):
    partes = []
    if d.get("objetivo"):
        partes.append(f"<p><strong>Objetivo:</strong> {html.escape(d['objetivo'])}</p>")
    if d.get("consigna"):
        partes.append(f"<p><strong>Consigna:</strong> {html.escape(d['consigna'])}</p>")
    instrucciones = [i for i in d.get("instrucciones", []) if str(i).strip()]
    if instrucciones:
        items = "".join(f"<li>{html.escape(str(i))}</li>" for i in instrucciones)
        partes.append(f"<p><strong>Instrucciones:</strong></p><ul>{items}</ul>")
    if d.get("producto"):
        partes.append(f"<p><strong>Producto / evidencia:</strong> {html.escape(d['producto'])}</p>")
    if d.get("formato_entrega"):
        partes.append(f"<p><strong>Formato de entrega:</strong> {html.escape(d['formato_entrega'])}</p>")
    return "".join(partes)


def construir_tarea(numero, d, rubrica):
    titulo = str(d.get("titulo", "")).strip() or f"Actividad {numero:02d}"
    return {
        "numero": numero,
        "nombre_actual": f"Actividad {numero:02d}",
        "nuevo_nombre": f"Actividad {numero:02d} - {titulo}" if d.get("titulo") else f"Actividad {numero:02d}",
        "nueva_descripcion": construir_descripcion(d),
        "puntaje": d.get("puntaje", ""),
        "rubrica": rubrica,
    }


def validar_tareas(tareas):
    """Normaliza los datos y devuelve una lista de avisos. Lanza ValueError si hay errores graves."""
    avisos = []

    if not isinstance(tareas, list) or not tareas:
        raise ValueError("La IA no genero ninguna actividad.")

    total = 0.0
    for t in tareas:
        etiqueta = t["nombre_actual"]
        t["puntaje"] = numero_limpio(t["puntaje"], f"{etiqueta}: puntaje")
        total += float(t["puntaje"])

        if not t["rubrica"]:
            raise ValueError(f"{etiqueta}: no tiene criterios de evaluacion.")

        for j, crit in enumerate(t["rubrica"], start=1):
            ctx = f"{etiqueta}, indicador {j}"
            if not crit["titulo"]:
                raise ValueError(f"{ctx}: sin titulo.")
            if len(crit["niveles"]) < 2:
                raise ValueError(f"{ctx}: Moodle exige al menos 2 niveles.")

            for n in crit["niveles"]:
                n["puntos"] = numero_limpio(n["puntos"], f"{ctx}: puntos")
                if not n["desc"]:
                    raise ValueError(f"{ctx}: hay un nivel sin descripcion (revisa maleta.md).")
                if len(n["desc"]) < 25:
                    avisos.append(f"{ctx}: una descripcion es muy corta ('{n['desc']}'); revisa maleta.md.")

            # Moodle exige niveles ordenados por puntaje ascendente
            crit["niveles"].sort(key=lambda n: float(n["puntos"]))
            puntos = [float(n["puntos"]) for n in crit["niveles"]]
            if len(set(puntos)) != len(puntos):
                raise ValueError(f"{ctx}: hay niveles con el mismo puntaje.")
            if len(puntos) != 6:
                avisos.append(f"{ctx}: tiene {len(puntos)} niveles (se esperaban 6).")

    if abs(total - 100) > 0.01:
        avisos.append(f"Los puntajes de las actividades suman {total:g} (no 100).")

    return avisos


# ==========================================
# 6. TRABAJO EN SEGUNDO PLANO
# ==========================================

def ejecutar_trabajo(job_id, id_curso, ruta_pdf, carpeta):
    try:
        # --- Leer PDF (OCR local) ---
        actualizar(job_id, mensaje="Leyendo el PDF...", progreso=3)
        texto = extraer_texto(ruta_pdf, job_id)
        with open(os.path.join(carpeta, "maleta.md"), "w", encoding="utf-8") as f:
            f.write("# Maleta didactica (convertida desde PDF)\n\n" + texto)
        registrar(job_id, f"PDF convertido a texto ({len(texto)} caracteres). Guardado en {carpeta}\\maleta.md")

        fichas = dividir_actividades(texto)
        if not fichas:
            raise ValueError(
                "No se detectaron actividades en el PDF. Abre maleta.md en la carpeta del "
                "trabajo para ver que se leyo."
            )
        registrar(job_id, f"Se detectaron {len(fichas)} actividades.")

        # --- IA solo para titulo, objetivo, consigna, etc. (la rubrica se lee directo) ---
        client = Groq(api_key=GROQ_API_KEY)
        tareas = []
        puntajes = puntajes_de_tablas(texto, len(fichas))
        secuencia = texto_secuencia(texto)
        for i, (numero, trozo) in enumerate(fichas, start=1):
            actualizar(
                job_id,
                mensaje=f"La IA esta analizando la actividad {numero} ({i}/{len(fichas)})...",
                progreso=25 + int(17 * (i - 1) / len(fichas)),
            )
            texto_ficha, rubrica = separar_rubrica(trozo)
            if not rubrica:
                raise ValueError(f"Actividad {numero}: no se encontro la rubrica en el PDF (revisa maleta.md).")
            datos = analizar_ficha(client, numero, texto_ficha, job_id, secuencia)
            if numero in puntajes:
                datos["puntaje"] = str(puntajes[numero])
            tareas.append(construir_tarea(numero, datos, rubrica))

        # --- Validar ---
        actualizar(job_id, mensaje="Validando actividades y rubricas...", progreso=42)
        avisos = validar_tareas(tareas)
        for a in avisos:
            registrar(job_id, f"AVISO: {a}")

        ruta_json = os.path.join(carpeta, "tareas_generadas.json")
        with open(ruta_json, "w", encoding="utf-8") as f:
            json.dump(tareas, f, ensure_ascii=False, indent=4)
        registrar(job_id, f"JSON validado: {len(tareas)} actividades.")

        # --- Robot de Moodle ---
        actualizar(
            job_id,
            mensaje="El robot esta trabajando en Moodle. Mira la ventana de Chrome "
                    "(si pide iniciar sesion, hazlo alli).",
            progreso=45,
        )
        proceso = subprocess.Popen(
            [sys.executable, RUTA_ROBOT, id_curso, ruta_json],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=DIRECTORIO,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"},
        )

        fallos = []
        for linea in proceso.stdout:
            linea = linea.rstrip()
            registrar(job_id, linea)

            if linea.startswith("PROGRESO_LOGIN"):
                actualizar(job_id, mensaje="Inicia sesion en la ventana de Chrome que se abrio (tienes 5 minutos). El proceso continuara solo.", progreso=45)
                continue
            m = re.match(r"PROGRESO (\d+)/(\d+)", linea)
            if m:
                actual, total = int(m.group(1)), int(m.group(2))
                actualizar(
                    job_id,
                    mensaje=f"Moodle: actividad {actual} de {total}...",
                    progreso=45 + int(55 * (actual - 1) / max(total, 1)),
                )
            if linea.startswith("[FALLO]"):
                fallos.append(linea[len("[FALLO]"):].strip())

        proceso.wait()

        if proceso.returncode == 0:
            actualizar(
                job_id,
                estado="exito",
                mensaje="Proceso terminado. Verifica las actividades y rubricas en Moodle.",
                aviso=" ".join(avisos),
                progreso=100,
            )
        else:
            detalle = " | ".join(fallos) if fallos else "revisa el detalle del proceso."
            actualizar(
                job_id,
                estado="error",
                mensaje=f"El robot de Moodle termino con errores: {detalle}",
            )

    except Exception as e:
        registrar(job_id, f"ERROR GENERAL: {e}")
        actualizar(job_id, estado="error", mensaje=str(e))


@app.route('/ejecutar-moodle', methods=['POST'])
def ejecutar_moodle():
    id_curso = request.form.get('id_curso', '').strip()
    if not id_curso.isdigit() or int(id_curso) < 1:
        return jsonify({"status": "error", "message": "Debes proporcionar un ID de curso valido."}), 400

    archivo_pdf = request.files.get('pdf_file')
    if not archivo_pdf or not archivo_pdf.filename:
        return jsonify({"status": "error", "message": "No se selecciono ningun archivo PDF."}), 400
    if not archivo_pdf.filename.lower().endswith('.pdf'):
        return jsonify({"status": "error", "message": "El archivo debe tener formato PDF."}), 400
    if not os.path.exists(RUTA_ROBOT):
        return jsonify({"status": "error", "message": "No se encontro editar_tareas_completo.py"}), 500

    # Solo un robot a la vez (hay una sola ventana de Chrome / sesion de Moodle)
    with CANDADO:
        if any(t["estado"] == "procesando" for t in TRABAJOS.values()):
            return jsonify({
                "status": "error",
                "message": "Ya hay un proceso en marcha. Espera a que termine."
            }), 409

        job_id = uuid.uuid4().hex[:8]
        TRABAJOS[job_id] = {
            "estado": "procesando",
            "mensaje": "Iniciando...",
            "progreso": 0,
            "log": [],
        }

    carpeta = os.path.join(CARPETA_TRABAJOS, job_id)
    os.makedirs(carpeta, exist_ok=True)
    ruta_pdf = os.path.join(carpeta, "maleta.pdf")
    archivo_pdf.save(ruta_pdf)

    hilo = threading.Thread(
        target=ejecutar_trabajo,
        args=(job_id, id_curso, ruta_pdf, carpeta),
        daemon=True,
    )
    hilo.start()

    return jsonify({"status": "started", "job_id": job_id}), 202


# ==========================================
# 7. INICIAR APLICACION
# ==========================================

if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000, debug=False, threaded=True)
