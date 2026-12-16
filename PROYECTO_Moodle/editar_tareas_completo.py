"""
Robot de Moodle: crea/edita las tareas de un curso y les agrega su rubrica.

Uso:  python editar_tareas_completo.py <id_curso> [ruta_json]

Lineas que lee la pagina web:
    PROGRESO i/n      -> avance
    [OK] ...          -> tarea terminada
    [FALLO] ...       -> tarea con error
El programa termina con codigo 1 si alguna tarea fallo.
"""
import asyncio
import json
import os
import re
import sys
from urllib.parse import urljoin

from playwright.async_api import async_playwright

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def log(*args):
    print(*args, flush=True)


# ==========================================
# CONFIGURACION
# ==========================================

DIRECTORIO = os.path.dirname(os.path.abspath(__file__))

if len(sys.argv) < 2 or not sys.argv[1].strip().isdigit():
    log("ERROR: falta el ID del curso (numero).")
    sys.exit(1)

ID_CURSO = sys.argv[1].strip()
RUTA_JSON = sys.argv[2] if len(sys.argv) > 2 else os.path.join(DIRECTORIO, "tareas_generadas.json")
RUTA_SESION = os.path.join(DIRECTORIO, "sesion_moodle.json")

URL_BASE = os.getenv("MOODLE_URL", "https://malestasupds.milaulas.com").rstrip("/")
URL_CURSO = f"{URL_BASE}/course/view.php?id={ID_CURSO}"

SLOW_MO = int(os.getenv("SLOW_MO", "200"))            # milisegundos entre acciones
DEBUG = os.getenv("DEBUG", "0") == "1"                # capturas en cada paso
CREAR_SI_FALTA = os.getenv("CREAR_SI_FALTA", "1") == "1"
SECCION_NUEVAS = os.getenv("SECCION_NUEVAS", "1")     # seccion donde se crean tareas nuevas
ESPERA_LOGIN = 300                                    # segundos para iniciar sesion

try:
    with open(RUTA_JSON, "r", encoding="utf-8") as f:
        TAREAS = json.load(f)
    if isinstance(TAREAS, dict):
        TAREAS = [TAREAS]
    if not isinstance(TAREAS, list) or not TAREAS:
        raise ValueError("el JSON no contiene una lista de tareas")
except Exception as e:
    log(f"ERROR al leer el JSON ({RUTA_JSON}): {e}")
    sys.exit(1)

JS_ASIGNAR = """(el, v) => {
    el.value = v;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
}"""


# ==========================================
# UTILIDADES
# ==========================================

def primera_linea(e):
    texto = str(e).strip().splitlines()
    return texto[0] if texto else repr(e)


def es_login(url):
    return "/login/" in url


def cmid_de_url(url):
    m = re.search(r"[?&]id=(\d+)", url)
    return m.group(1) if m else None


def patron_nombre(tarea):
    """Patron para encontrar 'Actividad 01' sin confundirla con 'Actividad 10'."""
    nombre = tarea["nombre_actual"]
    m = re.match(r"\s*actividad\s*0*(\d+)\s*$", nombre, re.IGNORECASE)
    numero = tarea.get("numero") or (m.group(1) if m else None)
    if numero is not None and m:
        return re.compile(rf"Actividad\s*0*{int(numero)}(?!\d)", re.IGNORECASE)
    return re.compile(re.escape(nombre), re.IGNORECASE)


async def esperar_cuenta(locator, minimo, segundos=6):
    for _ in range(int(segundos * 4)):
        if await locator.count() >= minimo:
            return True
        await locator.page.wait_for_timeout(250)
    return await locator.count() >= minimo


async def captura(page, nombre):
    carpeta = os.path.join(DIRECTORIO, "debug")
    os.makedirs(carpeta, exist_ok=True)
    seguro = re.sub(r"[^\w\-]+", "_", nombre)
    try:
        await page.screenshot(path=os.path.join(carpeta, f"{seguro}.png"))
    except Exception:
        pass


# ==========================================
# SESION
# ==========================================

async def _ir(page, url):
    """Navega sin fallar si Moodle tarda: la pagina puede seguir cargando o pedir login."""
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        return True
    except Exception as e:
        log(f"AVISO: la pagina tarda en cargar ({primera_linea(e)}); se sigue esperando.")
        return False


async def _en_curso(page):
    try:
        return await page.locator("body.path-course-view").count() > 0
    except Exception:
        return False   # la pagina esta cambiando (navegacion en curso)


async def asegurar_sesion(page, context):
    log("Abriendo el curso...")
    await _ir(page, URL_CURSO)

    avisado = False
    reintento_curso = False
    for _ in range(ESPERA_LOGIN):
        if await _en_curso(page):
            break
        try:
            url = page.url
        except Exception:
            url = ""
        en_moodle = url.startswith(URL_BASE)
        if not en_moodle or es_login(url):
            reintento_curso = False
            if not avisado:
                log(f">>> Inicia sesion en la ventana de Chrome (tienes {ESPERA_LOGIN // 60} minutos).")
                log("PROGRESO_LOGIN")
                avisado = True
        elif avisado and not reintento_curso:
            # ya inicio sesion y Moodle la mando a otra pagina (ej. el panel): volver al curso
            reintento_curso = True
            await _ir(page, URL_CURSO)
        await page.wait_for_timeout(1000)
    else:
        raise RuntimeError(
            "No se pudo abrir el curso: no se inicio sesion a tiempo o el ID del curso es incorrecto."
        )

    await context.storage_state(path=RUTA_SESION)
    log("Sesion lista.")


# ==========================================
# TAREAS: BUSCAR / CREAR / EDITAR
# ==========================================

async def buscar_cmid(page, tarea):
    await page.goto(URL_CURSO)
    await page.wait_for_load_state("domcontentloaded")
    enlaces = page.locator('a[href*="/mod/assign/view.php"]').filter(has_text=patron_nombre(tarea))
    hrefs = await enlaces.evaluate_all("els => els.map(e => e.href)")
    ids = []
    for h in hrefs:
        c = cmid_de_url(h)
        if c and c not in ids:
            ids.append(c)
    if len(ids) > 1:
        log(f"AVISO: {tarea['nombre_actual']} coincide con {len(ids)} tareas; se usa la primera.")
    return ids[0] if ids else None


async def escribir_descripcion(page, texto):
    es_html = texto.lstrip().startswith("<")
    html = texto if es_html else f"<p>{texto}</p>"

    try:
        await page.wait_for_selector('iframe[id^="id_introeditor"]', timeout=15000)
    except Exception:
        pass

    # 1) API de TinyMCE
    ok = await page.evaluate(
        """(html) => {
            const t = window.tinymce || window.tinyMCE;
            const ed = t && t.get ? t.get('id_introeditor') : null;
            if (ed) { ed.setContent(html); ed.save(); return true; }
            return false;
        }""",
        html,
    )
    if ok:
        return

    # 2) Escribir directo en el iframe del editor
    try:
        cuerpo = page.frame_locator('iframe[id^="id_introeditor"]').locator("body")
        await cuerpo.evaluate("(el, h) => { el.innerHTML = h; }", html)
        return
    except Exception:
        pass

    # 3) Textarea simple (editor desactivado)
    await page.locator("#id_introeditor").evaluate(JS_ASIGNAR, html)


async def llenar_ajustes(page, tarea):
    """Llena nombre, puntaje y descripcion en la pagina de ajustes de la tarea."""
    await page.wait_for_selector("#id_name", timeout=20000)
    await page.locator("#id_name").fill(tarea["nuevo_nombre"])

    puntaje = str(tarea["puntaje"]).strip()
    if puntaje:
        try:
            campo = page.locator("#id_grade_modgrade_point")
            if await campo.count() == 0:
                campo = page.get_by_label(re.compile(r"Calificaci[oó]n m[aá]xima|Puntuaci[oó]n m[aá]xima", re.I))
            await campo.first.fill(puntaje, timeout=5000)
        except Exception:
            log("AVISO: no se pudo poner el puntaje maximo (campo no encontrado).")

    descripcion = str(tarea.get("nueva_descripcion", "")).strip()
    if descripcion:
        await escribir_descripcion(page, descripcion)


async def guardar_ajustes(page):
    boton = page.locator("#id_submitbutton2")
    if await boton.count() == 0:
        boton = page.locator("#id_submitbutton")
    async with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
        await boton.first.click()

    if "modedit.php" in page.url:
        errores = await page.locator(".invalid-feedback:visible, .error:visible").all_inner_texts()
        detalle = " | ".join(e.strip() for e in errores if e.strip()) or "formulario con errores"
        raise RuntimeError(f"Moodle no acepto los ajustes: {detalle}")


async def editar_tarea(page, cmid, tarea):
    log(" -> Editando nombre, puntaje y descripcion...")
    await page.goto(f"{URL_BASE}/course/modedit.php?update={cmid}")
    await llenar_ajustes(page, tarea)
    await guardar_ajustes(page)


async def crear_tarea(page, tarea):
    log(" -> La tarea no existe: creandola...")
    await page.goto(
        f"{URL_BASE}/course/modedit.php?add=assign&course={ID_CURSO}&section={SECCION_NUEVAS}&return=0"
    )
    await llenar_ajustes(page, tarea)
    await guardar_ajustes(page)
    cmid = cmid_de_url(page.url)
    if not cmid:
        raise RuntimeError("Se creo la tarea pero no se pudo leer su ID.")
    return cmid


# ==========================================
# RUBRICA
# ==========================================

async def pulsar(locator):
    """Clic por JavaScript (sirve aunque el boton este oculto hasta pasar el mouse)."""
    await locator.evaluate("el => el.click()")


async def borrar_por_patron(fila, patron):
    """Borra el ultimo boton '[delete]' de la fila cuyo name cumple el patron."""
    botones = fila.locator('input[name$="[delete]"]')
    nombres = await botones.evaluate_all("els => els.map(e => e.name)")
    indices = [i for i, n in enumerate(nombres) if re.search(patron, n)]
    if not indices:
        raise RuntimeError("No se encontro el boton para borrar.")
    await pulsar(botones.nth(indices[-1]))


async def rellenar_editor_rubrica(page, tarea):
    criterios = tarea["rubrica"]
    filas = page.locator("tr.criterion")
    await page.wait_for_selector("tr.criterion", timeout=20000)

    # Nombre de la rubrica (obligatorio)
    await page.locator("#id_name").fill(f"Rubrica - {tarea['nuevo_nombre']}"[:120])

    # Cantidad de criterios
    while await filas.count() < len(criterios):
        antes = await filas.count()
        await pulsar(page.locator('input[name="rubric[addcriterion]"]').first)
        if not await esperar_cuenta(filas, antes + 1):
            raise RuntimeError("No se pudo anadir un criterio.")
    while await filas.count() > len(criterios):
        antes = await filas.count()
        await borrar_por_patron(filas.last, r"^rubric\[criteria\]\[[^\]]+\]\[delete\]$")
        await page.wait_for_timeout(500)
        if await filas.count() >= antes:
            raise RuntimeError("No se pudo borrar un criterio sobrante.")

    # Criterios y niveles
    for i, crit in enumerate(criterios):
        fila = filas.nth(i)
        niveles = sorted(crit["niveles"], key=lambda n: float(n["puntos"]))
        definiciones = fila.locator('textarea[name$="[definition]"]')

        while await definiciones.count() < len(niveles):
            antes = await definiciones.count()
            await pulsar(fila.locator('input.addlevel, input[name$="addlevel"]').first)
            if not await esperar_cuenta(definiciones, antes + 1):
                raise RuntimeError(f"Criterio {i + 1}: no se pudo anadir un nivel.")
        while await definiciones.count() > len(niveles):
            antes = await definiciones.count()
            await borrar_por_patron(fila, r"\[levels\]\[[^\]]+\]\[delete\]$")
            await page.wait_for_timeout(500)
            if await definiciones.count() >= antes:
                raise RuntimeError(f"Criterio {i + 1}: no se pudo borrar un nivel sobrante.")

        await fila.locator('textarea[name$="[description]"]').first.evaluate(JS_ASIGNAR, crit["titulo"])
        puntajes = fila.locator('input[name$="[score]"]')
        for j, nivel in enumerate(niveles):
            await definiciones.nth(j).evaluate(JS_ASIGNAR, nivel["desc"])
            await puntajes.nth(j).evaluate(JS_ASIGNAR, str(nivel["puntos"]))


async def crear_rubrica(page, cmid, tarea):
    """Devuelve 'creada' o 'ya existia'. Lanza error si no se pudo."""
    log(" -> Buscando 'Calificacion avanzada'...")
    await page.goto(f"{URL_BASE}/mod/assign/view.php?id={cmid}")
    enlace = page.locator('a[href*="/grade/grading/manage.php"]')
    if await enlace.count() == 0:
        raise RuntimeError("No aparece 'Calificacion avanzada' en la tarea (revisa tus permisos).")
    await page.goto(urljoin(page.url, await enlace.first.get_attribute("href")))
    await page.wait_for_load_state("domcontentloaded")

    # Metodo de calificacion activo debe ser 'Rubrica'
    selector = page.locator('select[name="setmethod"]')
    if await selector.count() > 0 and await selector.input_value() != "rubric":
        log(" -> Cambiando el metodo de calificacion a Rubrica...")
        try:
            async with page.expect_navigation(wait_until="domcontentloaded", timeout=15000):
                await selector.select_option("rubric")
        except Exception:
            pass
        await page.wait_for_load_state("domcontentloaded")
        selector = page.locator('select[name="setmethod"]')
        if await selector.count() > 0 and await selector.input_value() != "rubric":
            raise RuntimeError("No se pudo activar el metodo 'Rubrica'.")

    nuevo = page.get_by_text(re.compile(r"desde cero", re.IGNORECASE))
    if await nuevo.count() == 0:
        if await page.locator('a[href*="/form/rubric/edit.php"]').count() > 0:
            return "ya existia"
        raise RuntimeError("No aparece la opcion para crear la rubrica desde cero.")

    log(" -> Creando rubrica desde cero...")
    async with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
        await nuevo.first.click()

    await rellenar_editor_rubrica(page, tarea)

    log(" -> Guardando rubrica...")
    boton = page.locator('input[name="saverubric"]')
    if await boton.count() == 0:
        boton = page.get_by_role("button", name=re.compile(r"Guardar r[uú]brica", re.IGNORECASE))
    async with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
        await boton.first.click()

    if "/form/rubric/edit.php" in page.url:
        errores = await page.locator(".error:visible, .alert-danger:visible, .invalid-feedback:visible").all_inner_texts()
        detalle = " | ".join(e.strip() for e in errores if e.strip()) or "formulario con errores"
        raise RuntimeError(f"Moodle rechazo la rubrica: {detalle}")

    return "creada"


# ==========================================
# PROGRAMA PRINCIPAL
# ==========================================

async def main():
    fallos = 0

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=SLOW_MO)
        opciones = {"storage_state": RUTA_SESION} if os.path.exists(RUTA_SESION) else {}
        context = await browser.new_context(**opciones)
        context.set_default_timeout(20000)
        context.set_default_navigation_timeout(60000)
        page = await context.new_page()
        page.on("dialog", lambda d: asyncio.ensure_future(d.accept()))  # confirmaciones de Moodle

        try:
            await asegurar_sesion(page, context)
        except Exception as e:
            log(f"[FALLO] Sesion/curso: {primera_linea(e)}")
            await browser.close()
            return len(TAREAS)

        for i, tarea in enumerate(TAREAS, start=1):
            nombre = tarea["nombre_actual"]
            log(f"PROGRESO {i}/{len(TAREAS)}")
            log(f"PROCESANDO: {nombre}")

            try:
                cmid = await buscar_cmid(page, tarea)
                if cmid:
                    await editar_tarea(page, cmid, tarea)
                elif CREAR_SI_FALTA:
                    cmid = await crear_tarea(page, tarea)
                else:
                    raise RuntimeError("La tarea no existe en el curso.")

                estado_rubrica = await crear_rubrica(page, cmid, tarea)
                log(f"[OK] {nombre}: ajustes guardados, rubrica {estado_rubrica}.")
                if DEBUG:
                    await captura(page, f"ok_{nombre}")

            except Exception as e:
                fallos += 1
                log(f"[FALLO] {nombre}: {primera_linea(e)}")
                await captura(page, f"fallo_{nombre}")

        await browser.close()

    log(f"RESUMEN: {len(TAREAS) - fallos} correctas, {fallos} con error.")
    return fallos


if __name__ == "__main__":
    sys.exit(1 if asyncio.run(main()) else 0)
