
import asyncio
from playwright.async_api import async_playwright

URL_CURSO = "https://malestasupds.milaulas.com/course/view.php?id=2" 

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=1000)
        context = await browser.new_context(storage_state="sesion_moodle.json")
        page = await context.new_page()

        print("Abriendo el curso...")
        await page.goto(URL_CURSO)
        
        try:
            await page.get_by_role("button", name="Activar edición").click(timeout=3000)
        except:
            pass 

        await page.wait_for_timeout(2000)

        print("Buscando el botón de añadir contenido...")
        boton = page.get_by_text("Añadir contenido").first
        await boton.evaluate("node => { let btn = node.closest('button'); if(btn) btn.click(); else node.click(); }")
        
        await page.wait_for_timeout(2000)

        print("Seleccionando 'Tarea'...")
        await page.get_by_text("Tarea", exact=True).first.click(timeout=5000)
        await page.wait_for_timeout(4000)

        print("Rellenando el formulario...")
        
        # 1. Nombre (limpiamos primero por si acaso)
        nombre_input = page.get_by_label("Nombre de la tarea")
        await nombre_input.fill("")
        await nombre_input.fill("Actividad 01 (Grupal) 10 puntos asignados al criterio de verificación #1")
        
        # 2. Descripción (Entrar al iframe de TinyMCE y escribir)
        descripcion = "En equipos, analicen la ficha técnica asignada de una turbina con fallas registradas en Santa Cruz: identifiquen el tipo de movimiento presente, calculen variables cinemáticas clave y señalen dónde el modelo teórico diverge del comportamiento real reportado."
        try:
            # Buscamos el iframe del editor y escribimos en su body
            frame = page.frame_locator('iframe[id^="id_introeditor"]')
            await frame.locator("body").click()
            await frame.locator("body").fill(descripcion)
            print("✅ Descripción escrita.")
        except Exception as e:
            print("⚠️ No se pudo escribir en el editor de descripción:", e)

        # 3. Calificación máxima
        try:
            # Buscamos el campo de calificación
            await page.get_by_label("Calificación máxima").fill("10")
            print("✅ Calificación máxima establecida en 10.")
        except:
            print("⚠️ No se encontró el campo de calificación a simple vista.")

        print("⏳ Pausa de 10 segundos para que revises la pantalla antes de guardar...")
        await page.wait_for_timeout(10000)

        print("Guardando la tarea...")
        try:
            # En tu captura el botón dice "Guardar cambios y mostrar"
            await page.get_by_role("button", name="Guardar cambios y mostrar").click(timeout=5000)
        except:
            try:
                await page.get_by_role("button", name="Guardar cambios y regresar al curso").click(timeout=5000)
            except:
                print("❌ No se encontró el botón de guardar.")

        print("✅ Proceso terminado. Esperando 5 segundos...")
        await page.wait_for_timeout(5000)
        await browser.close()

asyncio.run(main())