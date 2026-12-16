# Carga de Maletas a Moodle

Sube una Maleta Didáctica (PDF) y el robot crea las tareas y rúbricas en tu curso de Moodle.

## Instalación
```
pip install flask groq python-dotenv playwright pymupdf pytesseract pillow
playwright install chromium
```
Instala también [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) con el idioma **Spanish**.

## Configuración
Copia `.env.example` como `.env` y completa `GROQ_API_KEY` (nunca subas el `.env`).

## Uso
```
python app_web.py
```
Abre http://127.0.0.1:5000, sube el PDF, escribe el ID del curso y, cuando se abra Chrome, inicia sesión en Moodle.
Sistema de carga automática de maletas didácticas. Para ejecutarlo, descarga el código, instala Python, ejecuta pip install -r requirements.txt y luego python app_web.py<img width="1281" height="956" alt="image" src="https://github.com/user-attachments/assets/95a3a933-0804-422c-8278-7cf9e37a294d" />
