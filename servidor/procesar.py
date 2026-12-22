"""
Logica de lectura y analisis de la maleta (sin robot de Moodle).
PDF -> OCR (lector_pdf) -> rubricas leidas celda por celda -> IA (Groq) solo para titulo,
objetivo, consigna, etc. -> lista de tareas validada, lista para que la extension la aplique.
"""
import html
import json
import re
import time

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



def llamar_groq(client, modelo, prompt, log):
    ultimo_error = None
    for intento, con_formato in enumerate([True, False, False]):
        try:
            args = dict(
                model=modelo,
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
            log(f"Intento {intento + 1} fallido: {e}")
            time.sleep(5 * (intento + 1))
    raise ValueError(f"La IA no pudo procesar el documento: {ultimo_error}")


def texto_secuencia(texto):
    """Tabla 'Secuencia didactica' (lista de actividades con sus titulos limpios), si existe."""
    m = re.search(r"Secuencia did[aá]ctica", texto, re.IGNORECASE)
    if not m:
        return ""
    fin = RE_FICHAS.search(texto, m.end())
    return texto[m.end(): fin.start() if fin else m.end() + 2500][:3000]


def analizar_ficha(client, modelo, numero, texto, log, secuencia=""):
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
    return llamar_groq(client, modelo, prompt, log)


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

    # Una actividad con 100 puntos entre varias suele ser el total del curso mal leido:
    # se corrige con lo que falta para sumar 100 (y se avisa para que el docente lo revise).
    if abs(total - 100) > 0.01 and len(tareas) > 1:
        sospechosas = [t for t in tareas if float(t["puntaje"]) >= 100]
        if len(sospechosas) == 1:
            t = sospechosas[0]
            resto = 100 - (total - float(t["puntaje"]))
            if resto > 0:
                avisos.append(f"{t['nombre_actual']}: el puntaje leido era {float(t['puntaje']):g} (parece el total del curso); "
                              f"se corrigio a {resto:g} para que todo sume 100. Revisalo.")
                t["puntaje"] = f"{resto:g}"
                total = 100.0

    if abs(total - 100) > 0.01:
        avisos.append(f"Los puntajes de las actividades suman {total:g} (no 100).")

    return avisos

def procesar_pdf(ruta_pdf, client, modelo, avance, estado, log):
    """
    Devuelve (tareas, avisos, texto_md).
      avance(n, total)         -> progreso de lectura de paginas
      estado(mensaje, pct)     -> mensaje y porcentaje para el docente
      log(texto)               -> registro (visible para el administrador)
    """
    try:
        from lector_pdf import leer_maleta
    except ImportError as e:
        raise ValueError(f"Falta una libreria del servidor para leer el PDF: {e}")

    estado("Leyendo el PDF...", 3)
    try:
        texto = leer_maleta(ruta_pdf, avance)
    except RuntimeError as e:
        raise ValueError(str(e))
    log(f"PDF convertido a texto ({len(texto)} caracteres).")

    fichas = dividir_actividades(texto)
    if not fichas:
        raise ValueError(
            "No se detectaron actividades en el PDF. Debe ser una Maleta Didactica con "
            "fichas y rubricas de 3 indicadores."
        )
    log(f"Se detectaron {len(fichas)} actividades.")

    tareas = []
    puntajes = puntajes_de_tablas(texto, len(fichas))
    secuencia = texto_secuencia(texto)
    for i, (numero, trozo) in enumerate(fichas, start=1):
        estado(f"La IA esta analizando la actividad {numero} ({i}/{len(fichas)})...",
               25 + int(70 * (i - 1) / len(fichas)))
        texto_ficha, rubrica = separar_rubrica(trozo)
        if not rubrica:
            raise ValueError(f"Actividad {numero}: no se encontro la rubrica en el PDF.")
        datos = analizar_ficha(client, modelo, numero, texto_ficha, log, secuencia)
        if numero in puntajes:
            datos["puntaje"] = str(puntajes[numero])
        tareas.append(construir_tarea(numero, datos, rubrica))

    estado("Validando actividades y rubricas...", 96)
    avisos = validar_tareas(tareas)
    for a in avisos:
        log(f"AVISO: {a}")
    return tareas, avisos, texto
