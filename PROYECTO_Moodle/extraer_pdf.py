import pymupdf
import pytesseract
from PIL import Image
import io
import os

# Configuración de Tesseract
_ruta = os.getenv("TESSERACT_CMD", r"C:\Program Files\Tesseract-OCR\tesseract.exe").strip().strip('"').strip("'")
_ruta = _ruta.replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
pytesseract.pytesseract.tesseract_cmd = _ruta

IDIOMA = "spa"

def convertir_pdf_a_markdown(ruta_pdf):
    if not os.path.exists(ruta_pdf):
        raise FileNotFoundError(f"No existe el archivo: {ruta_pdf}")

    documento = pymupdf.open(ruta_pdf)
    contenido = []

    contenido.append("# CONTENIDO DE LA MALETA DIDÁCTICA\n")

    for numero, pagina in enumerate(documento, start=1):
        print(f"Procesando página {numero}/{len(documento)}...")

        # Renderizar página como imagen
        pix = pagina.get_pixmap(matrix=pymupdf.Matrix(2, 2))
        imagen = Image.open(
            io.BytesIO(pix.tobytes("png"))
        )

        # Reconocer texto en español
        texto = pytesseract.image_to_string(
            imagen,
            lang=IDIOMA,
            config="--psm 3"
        )

        contenido.append(f"\n## Página {numero}\n")
        contenido.append(texto.strip())

    documento.close()

    ruta_md = os.path.splitext(ruta_pdf)[0] + ".md"

    with open(ruta_md, "w", encoding="utf-8") as archivo:
        archivo.write("\n\n".join(contenido))

    print("\nConversión finalizada.")
    print(f"Archivo Markdown generado: {ruta_md}")

    return ruta_md


if __name__ == "__main__":
    ruta = input("Introduce la ruta completa del PDF: ").strip().strip('"')
    convertir_pdf_a_markdown(ruta)