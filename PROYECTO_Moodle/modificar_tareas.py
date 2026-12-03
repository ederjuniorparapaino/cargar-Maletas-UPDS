import asyncio
from playwright.async_api import async_playwright

URL_CURSO = "https://malestasupds.milaulas.com/course/view.php?id=2" 

# Diccionario con las tareas que quieres modificar
TAREAS_A_MODIFICAR = [
    {
        "nombre_actual": "Actividad 01 (Grupal) 10 puntos asignados al criterio de verificación #1",
        "nueva_descripcion": "En equipos, analicen la ficha técnica asignada de una turbina con fallas registradas en Santa Cruz: identifiquen el tipo de movimiento presente, calculen variables cinemáticas clave y señalen dónde el modelo teórico diverge del comportamiento real reportado.",
        "puntaje": "10"
    },
    {
        "nombre_actual": "Actividad 02 (Individual) 20 puntos asignados al criterio de verificación #1",
        "nueva_descripcion": "Resuelve individualmente tres problemas numéricos de complejidad creciente: calcula energía disipada por rozamiento en ejes de turbina, determina momentum en colisiones de mecanismos de transmisión y verifica condiciones de equilibrio en estructuras de soporte de plantas generadoras de Santa Cruz.",
        "puntaje": "20"
    }
    # Puedes agregar más tareas aquí
]

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=1000)
        context = await browser.new_context(storage_state="sesion_moodle.json")
        page = await context.new_page()

        print("Abriendo el curso...")
        await page.goto(URL_CURSO)
        
        # Activar edición
        try:
            await page.get_by_role("button", name="Activar edición").click(timeout=3000)
        except:
            pass 

        await page.wait_for_timeout(2000)

        for tarea in TAREAS_A_MODIFICAR:
            print(f"\n--- Buscando: {tarea['nombre_actual']} ---")
            
            try:
                # Buscamos el enlace de la tarea en el curso
                enlace_tarea = page.get_by_role("link", name=tarea['nombre_actual'], exact=True).first
                
                # Si no lo encuentra en la página principal, hacemos scroll
                if await enlace_tarea.count() == 0:
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    await page.wait_for_timeout(1000)

                await enlace_tarea.click()
                await page.wait_for_timeout(2000)

                print("Entrando a Configuración...")
                # En Moodle, el botón para editar se llama "Configuración" en la barra superior
                await page.get_by_role("link", name="Editar ajustes").first.click()
                await page.wait_for_timeout(3000)

                print("Modificando Nombre y Descripción...")
                # 1. Nombre (mantenemos el mismo)
                await page.get_by_label("Nombre de la tarea").fill(tarea['nombre_actual'])
                
                # 2. Descripción
                frame = page.frame_locator('iframe[id^="id_introeditor"]')
                await frame.locator("body").click()
                await frame.locator("body").fill(tarea['nueva_descripcion'])

                # 3. Puntaje
                try:
                    await page.get_by_label("Calificación máxima").fill(tarea['puntaje'])
                except:
                    print("⚠️ No se encontró el campo de calificación.")

                print("Guardando cambios...")
                try:
                    await page.get_by_role("button", name="Guardar cambios y mostrar").click(timeout=5000)
                except:
                    await page.get_by_role("button", name="Guardar cambios y regresar al curso").click(timeout=5000)

                print(f"✅ {tarea['nombre_actual']} modificada con éxito.")
                await page.wait_for_timeout(2000)

            except Exception as e:
                print(f"❌ No se pudo modificar la tarea. Error: {e}")
                # Volver al curso por si acaso
                await page.goto(URL_CURSO)
                await page.wait_for_timeout(2000)

        print("\nProceso terminado.")
        await browser.close()

asyncio.run(main())