# Carga de Maletas UPDS — Guía de despliegue (Render + extensión de Chrome)

## Cómo funciona
1. El docente entra al link con su **cuenta Google institucional**.
2. Sube el PDF de su maleta; el servidor lo lee (OCR + IA) y muestra las actividades.
3. Con la **extensión de Chrome**, las tareas y rúbricas se crean en el Moodle del docente usando **su propia sesión**. El servidor nunca ve contraseñas ni cookies de Moodle.
4. Tú (administrador) ves en `/admin` quién procesó qué y los errores.

## 1. Subir el código a GitHub
Sube esta carpeta (`Dockerfile`, `render.yaml`, `servidor/`, `extension_src/`). **No subas** `.env` (ya está en `.gitignore`).

## 2. Google Cloud (login institucional)
1. https://console.cloud.google.com → crea un proyecto → *APIs y servicios* → *Pantalla de consentimiento de OAuth*: tipo **Interno** si tu universidad usa Google Workspace (así solo entran cuentas de la organización); si no, **Externo** (el filtro por dominio de la app sigue activo).
2. *Credenciales* → *Crear credenciales* → *ID de cliente de OAuth* → *Aplicación web*.
3. **URI de redireccionamiento autorizado:** `https://TU-APP.onrender.com/auth/callback`
4. Copia el **Client ID** y el **Client Secret**.

## 3. Render
1. https://render.com → *New* → *Blueprint* (usa `render.yaml`) o *Web Service* con *Docker*.
2. Variables de entorno:

| Variable | Valor |
|---|---|
| `GROQ_API_KEY` | tu clave nueva de https://console.groq.com/keys (la anterior se pegó en el chat: **revócala**) |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | del paso 2 |
| `ALLOWED_DOMAINS` | dominio(s) de correo, ej. `upds.edu.bo` |
| `ADMIN_EMAILS` | tu correo institucional |
| `MOODLE_URL` | `https://malestasupds.milaulas.com` |
| `SECRET_KEY` | se genera sola con el blueprint |

3. **Plan:** el gratuito (512 MB, se duerme) suele fallar con el OCR. Usa **Starter** o superior.
4. Cuando esté publicado, comprueba `https://TU-APP.onrender.com/salud`.

## 4. Instalar la extensión (cada docente, una vez)
Dentro del sitio hay una guía: `/instalar-extension`. Resumen: descargar `/extension.zip` → descomprimir → `chrome://extensions` → *Modo de desarrollador* → *Cargar descomprimida*.
El zip se arma con la dirección de tu servidor, no hay que editar nada.
Para toda la universidad lo ideal es que TI la distribuya por política de Chrome Enterprise, o publicarla como "no listada" en Chrome Web Store.

## 5. Uso del docente
Subir PDF → escribir **ID** y **nombre exacto** del curso → *Leer mi maleta* → revisar → *Enviar a mi Moodle*. Si no está logueado en Moodle, inicia sesión en la pestaña que se abre y la extensión continúa sola.

## Límites a tener en cuenta
- Los trabajos viven en memoria: si Render reinicia, el docente vuelve a subir el PDF. Los PDF no se guardan.
- Groq gratis tiene límite de uso: con muchos docentes a la vez conviene un plan de pago.
- Si el docente ya tiene rúbrica en una tarea, la extensión **no la reemplaza** (lo avisa).
- La extensión fue probada contra un Moodle **simulado** con los mismos selectores del Moodle real; la primera corrida real debe hacerse en un curso de prueba.
- Si la universidad actualiza Moodle y cambia su HTML, hay que ajustar `extension_src/moodle.js`.
