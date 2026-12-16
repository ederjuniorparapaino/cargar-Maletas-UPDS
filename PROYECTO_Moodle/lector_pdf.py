"""
Lector local de maletas didacticas (PDF -> Markdown).

Funciona con PDFs que son imagenes. Usa Tesseract (OCR) pero lee las tablas de
rubricas CELDA POR CELDA (columna por columna), que es lo que evita que el texto
salga revuelto. No usa internet ni IA.

Cada celda de rubrica sale en una linea:
    INDICADOR 1: <nombre> | <nivel> (<puntos> puntos): <descriptor>
"""
import io
import os
import re
import unicodedata

import pymupdf
import pytesseract
from PIL import Image

def _buscar_tesseract():
    """Busca tesseract.exe: variable TESSERACT_CMD, PATH y carpetas habituales de Windows."""
    import shutil
    candidatos = []
    env = os.getenv("TESSERACT_CMD", "").strip().strip('"').strip("'")
    # Si el .env tenia comillas, \t \n \r (de \tesseract.exe) llegan como caracteres de control
    env = env.replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
    if env:
        candidatos.append(env)
    en_path = shutil.which("tesseract")
    if en_path:
        candidatos.append(en_path)
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                     os.environ.get("LOCALAPPDATA"), os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
                     r"C:\Program Files", r"C:\Program Files (x86)"):
            if base:
                candidatos.append(os.path.join(base, "Tesseract-OCR", "tesseract.exe"))
    for c in candidatos:
        if c and os.path.isfile(c):
            return c, candidatos
    return None, candidatos


_TESS, _TESS_PROBADOS = _buscar_tesseract()
if _TESS:
    pytesseract.pytesseract.tesseract_cmd = _TESS


def verificar_tesseract():
    """Lanza un error claro si Tesseract o el idioma no estan disponibles."""
    if not _TESS:
        raise RuntimeError(
            "No se encontro Tesseract. Rutas probadas: " + " | ".join(dict.fromkeys(c for c in _TESS_PROBADOS if c))
            + ". Instalalo (con el idioma Spanish) o pon en .env la ruta exacta de tesseract.exe en TESSERACT_CMD."
        )
    try:
        idiomas = pytesseract.get_languages(config="")
    except Exception as e:
        raise RuntimeError(f"Tesseract no responde ({_TESS}): {e}")
    if IDIOMA not in idiomas:
        raise RuntimeError(
            f"Tesseract esta en {_TESS} pero le falta el idioma '{IDIOMA}' (tiene: {', '.join(idiomas)}). "
            "Descarga spa.traineddata y copialo a la carpeta tessdata de Tesseract."
        )


IDIOMA = os.getenv("OCR_IDIOMA", "spa")
ESCALA = 3                      # resolucion de renderizado de cada pagina
NIVELES = ["No presento", "Preformal", "Receptivo", "Resolutivo", "Autonomo", "Estrategico"]

# Posicion relativa de las columnas por si no se encuentra el encabezado de la tabla
COLS_POR_DEFECTO = [0.132, 0.349, 0.442, 0.535, 0.628, 0.720, 0.813, 0.910]

RE_PUNTOS = re.compile(r"(\d+(?:[.,]\d+)?|[OoQ])\s*punt[oa]s?\b", re.IGNORECASE)
RE_INDICADOR = re.compile(r"INDICADOR\s*([0-9lI|]+)\s*(.*)", re.IGNORECASE | re.DOTALL)


def _norm(texto):
    t = unicodedata.normalize("NFD", texto)
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z]", "", t.lower())


def _ocr_bloque(img, psm=4):
    if img.height < 12 or img.width < 12:
        return ""
    return pytesseract.image_to_string(img, lang=IDIOMA, config=f"--psm {psm}").strip()


def _palabras(img):
    d = pytesseract.image_to_data(
        img, lang=IDIOMA, config="--psm 11", output_type=pytesseract.Output.DICT
    )
    out = []
    for i, t in enumerate(d["text"]):
        t = t.strip()
        if t:
            out.append({"t": t, "n": _norm(t), "x": d["left"][i], "y": d["top"][i],
                        "w": d["width"][i], "h": d["height"][i]})
    return out


def _buscar_encabezado(palabras):
    """Devuelve (y_encabezado, [x de las 7 columnas + borde final]) o None."""
    claves = {"preformal": None, "receptivo": None, "resolutivo": None,
              "autonomo": None, "estrategico": None}
    candidatos = {}
    for p in palabras:
        for k in claves:
            if p["n"] == k:
                candidatos.setdefault(k, []).append(p)
    if len(candidatos) < 4:
        return None

    # Se busca la fila (misma altura) donde coinciden mas nombres de nivel
    todos = [p for lst in candidatos.values() for p in lst]
    mejor = None
    for base in todos:
        fila = {k: next((p for p in lst if abs(p["y"] - base["y"]) < 18), None)
                for k, lst in candidatos.items()}
        n = sum(1 for v in fila.values() if v)
        if mejor is None or n > mejor[0]:
            mejor = (n, fila, base["y"])
    n, fila, y = mejor
    if n < 4:
        return None

    puntos = [(i, fila[k]["x"]) for i, k in enumerate(claves) if fila[k]]
    # x de la columna k (k=2..6 -> Preformal..Estrategico): ajuste lineal simple
    ancho = (puntos[-1][1] - puntos[0][1]) / max(puntos[-1][0] - puntos[0][0], 1)
    x_pref = puntos[0][1] - puntos[0][0] * ancho
    xs = [x_pref + (j - 1) * ancho for j in range(6)]         # No presento .. Estrategico
    x_ind = xs[0] - ancho
    for p in palabras:
        if p["n"] == "indicador" and abs(p["y"] - y) < 18 and p["x"] < xs[0]:
            x_ind = p["x"]
    columnas = [x_ind] + xs + [xs[-1] + ancho]
    return y, columnas


def _leer_tabla(gris, palabras, columnas_previas):
    """
    Busca filas 'INDICADOR n' y lee cada celda. Devuelve
    (filas, y_inicio_tabla, y_fin_tabla, columnas) o None si la pagina no tiene filas.
    """
    enc = _buscar_encabezado(palabras)
    columnas = enc[1] if enc else columnas_previas
    y_enc = enc[0] if enc else None
    ancho_pag = gris.width
    if columnas is None:
        columnas = [f * ancho_pag for f in COLS_POR_DEFECTO]

    x_min = columnas[0] - 40
    marcas = sorted(
        [p for p in palabras
         if p["n"] == "indicador" and p["t"].isupper() and x_min <= p["x"] <= columnas[1]],
        key=lambda p: p["y"],
    )
    if y_enc is not None:
        marcas = [m for m in marcas if m["y"] > y_enc]
    if not marcas:
        return None, y_enc, columnas

    tops = [m["y"] - 24 for m in marcas]
    ultimo = marcas[-1]["y"]
    fondos_puntos = [p["y"] + p["h"] for p in palabras
                     if p["n"].startswith("punt") and p["y"] > ultimo - 5
                     and columnas[1] - 20 <= p["x"] <= columnas[-1]]
    # Solo cuentan las etiquetas "N puntos" de la propia fila: se corta donde hay un
    # hueco grande (lo que sigue debajo ya es otra seccion de la pagina).
    seleccion = []
    for y in sorted(fondos_puntos):
        if seleccion and y - seleccion[-1] > 300:
            break
        seleccion.append(y)
    fondo_final = (max(seleccion) + 22) if seleccion else (ultimo + 330)
    fondo_final = min(fondo_final, gris.height)
    bordes_y = tops + [fondo_final]

    filas = []
    for r in range(len(marcas)):
        t, b = max(bordes_y[r], 0), bordes_y[r + 1] - (6 if r < len(marcas) - 1 else 0)
        celdas = []
        for c in range(7):
            izq = int(columnas[c] - 10)
            der = int(columnas[c + 1] - 10)
            # la celda del nombre del indicador es corta: no leer mas abajo de lo necesario
            fondo = min(b, t + 230) if c == 0 else b
            recorte = gris.crop((max(izq, 0), int(t), min(der, gris.width), int(fondo)))
            recorte = recorte.resize((recorte.width * 2, recorte.height * 2), Image.LANCZOS)
            texto = _ocr_bloque(recorte, psm=6)
            celdas.append(" ".join(texto.split()))
        filas.append(celdas)

    return {"filas": filas, "y0": tops[0] if y_enc is None else y_enc - 40,
            "y1": fondo_final}, y_enc, columnas


def _formatear_fila(celdas, orden):
    m = RE_INDICADOR.match(celdas[0])
    if m:
        numero = m.group(1).replace("l", "1").replace("I", "1").replace("|", "1")
        nombre = m.group(2).strip()
    else:
        numero, nombre = str(orden), celdas[0].strip()

    lineas = []
    for k in range(1, 7):
        texto = celdas[k]
        puntos = ""
        hallazgos = list(RE_PUNTOS.finditer(texto))
        if hallazgos:
            ult = hallazgos[-1]
            puntos = ult.group(1)
            puntos = "0" if puntos.upper() in ("O", "Q") else puntos.replace(",", ".")
            texto = (texto[:ult.start()] + texto[ult.end():]).strip()
        lineas.append(f"INDICADOR {numero}: {nombre} | {NIVELES[k - 1]} ({puntos} puntos): {texto}")
    return lineas


def _cerca(palabras, a, b):
    """y de las palabras 'a b' contiguas (a seguida de b en la misma linea)."""
    ys = []
    for p in palabras:
        if p["n"] == a:
            for q in palabras:
                if q["n"] == b and abs(q["y"] - p["y"]) < 14 and 0 < q["x"] - p["x"] < 260:
                    ys.append(p["y"])
                    break
    return ys


def _anclas_fichas(palabras, ancho, activo):
    """
    Cada ficha de actividad tiene un cuadro 'PUNTAJE' arriba a la derecha.
    Solo se cuentan los de la seccion 'Fichas guia y rubricas' (hasta 'Matriz consolidada').
    Devuelve ([y_superior de cada ficha], activo).
    """
    eventos = [(y, "ini") for y in _cerca(palabras, "fichas", "guia")]
    eventos += [(y, "fin") for y in _cerca(palabras, "matriz", "consolidada")]
    eventos += [(p["y"], "ficha") for p in palabras
                if p["n"] == "puntaje" and p["t"].isupper() and p["x"] > 0.75 * ancho]
    eventos.sort()

    fichas, finales = [], []
    for y, tipo in eventos:
        if tipo == "ini":
            activo = True
        elif tipo == "fin":
            if activo:
                finales.append(max(y - 20, 0))
            activo = False
        elif activo:
            fichas.append(max(y - 55, 0))
    return fichas, finales, activo


def leer_maleta(ruta_pdf, avance=None):
    """Convierte el PDF a Markdown. `avance(pagina, total)` es opcional."""
    verificar_tesseract()
    doc = pymupdf.open(ruta_pdf)
    total = len(doc)
    columnas = None
    salida = []
    contador = 0
    en_fichas = False

    for n, pagina in enumerate(doc, start=1):
        if avance:
            avance(n, total)

        pix = pagina.get_pixmap(matrix=pymupdf.Matrix(ESCALA, ESCALA))
        gris = Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")

        palabras = _palabras(gris)
        tabla, _, columnas = _leer_tabla(gris, palabras, columnas)

        # Eventos de la pagina ordenados de arriba hacia abajo
        eventos = []
        anclas, finales, en_fichas = _anclas_fichas(palabras, gris.width, en_fichas)
        for y in anclas:
            contador += 1
            eventos.append((y, y, "etiqueta", contador))
        for y in finales:
            eventos.append((y, y, "fin", None))
        if tabla:
            eventos.append((int(tabla["y0"]), int(tabla["y1"]), "tabla", tabla))
        eventos.sort(key=lambda e: e[0])

        partes = [f"\n<!-- pagina {n} -->"]
        cursor = 0
        for y0, y1, tipo, dato in eventos:
            y0 = max(y0, cursor)
            texto = _ocr_bloque(gris.crop((0, cursor, gris.width, y0))) if y0 > cursor else ""
            if texto:
                partes.append(texto)
            if tipo == "etiqueta":
                partes.append(f"\n=== ACTIVIDAD {dato:02d} ===")
                cursor = y0
            elif tipo == "fin":
                partes.append("\n=== FIN DE FICHAS ===")
                cursor = y0
            else:
                for i, fila in enumerate(dato["filas"], start=1):
                    partes.extend(_formatear_fila(fila, i))
                cursor = max(y1, cursor)
        resto = _ocr_bloque(gris.crop((0, cursor, gris.width, gris.height)))
        if resto:
            partes.append(resto)

        salida.append("\n".join(partes))

    doc.close()
    return "\n".join(salida)


if __name__ == "__main__":
    import sys
    ruta = sys.argv[1] if len(sys.argv) > 1 else input("Ruta del PDF: ").strip().strip('"')
    md = leer_maleta(ruta, lambda n, t: print(f"Pagina {n}/{t}...", flush=True))
    destino = os.path.splitext(ruta)[0] + ".md"
    with open(destino, "w", encoding="utf-8") as f:
        f.write("# Maleta didactica (convertida desde PDF)\n" + md)
    print("Archivo generado:", destino)