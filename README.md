# Carga de Maletas a Moodle (versión web)

Los docentes suben el PDF de su Maleta Didáctica. El servidor lo lee (OCR + IA) y una
**extensión de Chrome** crea las tareas y rúbricas en el Moodle del docente, usando la sesión
del propio docente. El servidor nunca ve contraseñas ni cookies de Moodle.

## Estructura
- `servidor/`: aplicación web (Flask): login con Google, lectura del PDF, panel `/admin`.
- `extension_src/`: extensión de Chrome (se descarga desde el sitio en `/extension.zip`).
- `Dockerfile` y `render.yaml`: despliegue en Render.
- `GUIA_DESPLIEGUE.md`: pasos de despliegue (Google, Render, extensión).

## Variables de entorno (nunca se suben a Git)
`GROQ_API_KEY`, `SECRET_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`,
`ALLOWED_DOMAINS`, `ADMIN_EMAILS`, `MOODLE_URL`. Ver `.env.example`.

## Uso del docente
1. Entrar al link con la cuenta institucional.
2. Instalar la extensión (`/instalar-extension`), una sola vez.
3. Subir el PDF, escribir el ID y el nombre exacto del curso, leer y revisar las actividades.
4. Pulsar **Enviar a mi Moodle**.
