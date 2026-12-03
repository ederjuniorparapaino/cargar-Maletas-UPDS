vscode_lsp_terminal_prompt_tracker= {}
import asyncio
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:
        # Abrimos el navegador visible
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()

        print("Abriendo Moodle...")
        await page.goto("https://malestasupds.milaulas.com/my/")

        print("👉 POR FAVOR, INICIA SESIÓN MANUALMENTE EN LA VENTANA DEL NAVEGADOR.")
        print("👉 Tienes 60 segundos para loguearte...")
        
        # Esperamos 60 segundos para que te loguees
        await page.wait_for_timeout(60000)

        # Guardamos la sesión (cookies) para no tener que loguearnos cada vez
        await context.storage_state(path="sesion_moodle.json")
        print("✅ Sesión guardada en 'sesion_moodle.json'.")

        await browser.close()

asyncio.run(main())