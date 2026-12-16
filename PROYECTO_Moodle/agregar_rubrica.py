import asyncio
from playwright.async_api import async_playwright

# URL de la tarea que acabamos de crear. 
# OJO: Debes copiar la URL real de tu tarea desde el navegador.
# Se ve algo como: https://malestasupds.milaulas.com/mod/assign/view.php?id=XX
URL_TAREA = "https://malestasupds.milaulas.com/mod/assign/view.php?id=8" # <-- CAMBIA EL ID

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=1000)
        context = await browser.new_context(storage_state="sesion_moodle.json")
        page = await context.new_page()

        print("Abriendo la tarea...")
        await page.goto(URL_TAREA)
        
        print("Entrando a 'Calificación avanzada'...")
        await page.get_by_role("link", name="Calificación avanzada").click()
        await page.wait_for_timeout(2000)

        print("Seleccionando 'Definir nueva rúbrica desde cero'...")
        # Buscamos el botón de agregar rúbrica
        try:
            await page.get_by_role("button", name="Definir nueva rúbrica desde cero").click(timeout=5000)
        except:
            # A veces es un enlace
            await page.get_by_role("link", name="Definir nueva rúbrica desde cero").click(timeout=5000)

        await page.wait_for_timeout(3000)

        print("Llenando los criterios de la rúbrica...")
        # Por defecto, Moodle pone 3 criterios, que son justo los que necesitamos.
        
        # CRITERIO 1
        await page.locator('input[name="rubric[criteria][0][description]"]').fill("Identificación y clasificación del tipo de movimiento presente en la turbina analizada")
        await page.locator('textarea[name="rubric[criteria][0][levels][0][definition]"]').fill("Menciona tipos de movimiento sin relacionarlos con la turbina analizada.")
        await page.locator('textarea[name="rubric[criteria][0][levels][3][definition]"]').fill("Clasifica correctamente el movimiento predominante con justificación aceptable.")
        await page.locator('input[name="rubric[criteria][0][levels][3][score]"]').fill("4") # Puntaje máximo

        # CRITERIO 2
        await page.locator('input[name="rubric[criteria][1][description]"]').fill("Cálculo de variables cinemáticas (desplazamiento, velocidad, aceleración) a partir de los datos de la ficha técnica")
        await page.locator('textarea[name="rubric[criteria][1][levels][0][definition]"]').fill("Intenta cálculos sin aplicar ecuaciones cinemáticas correctamente.")
        await page.locator('textarea[name="rubric[criteria][1][levels][3][definition]"]').fill("Calcula las variables principales con ecuaciones correctas y unidades coherentes.")
        await page.locator('input[name="rubric[criteria][1][levels][3][score]"]').fill("3") # Puntaje máximo

        # CRITERIO 3
        await page.locator('input[name="rubric[criteria][2][description]"]').fill("Detección y argumentación de discrepancias entre el modelo cinemático teórico y el comportamiento real reportado")
        await page.locator('textarea[name="rubric[criteria][2][levels][0][definition]"]').fill("Señala diferencias superficiales sin argumentación técnica ni física.")
        await page.locator('textarea[name="rubric[criteria][2][levels][3][definition]"]').fill("Detecta discrepancias relevantes y las vincula con variables cinemáticas del caso.")
        await page.locator('input[name="rubric[criteria][2][levels][3][score]"]').fill("3") # Puntaje máximo

        print("⏳ Pausa de 10 segundos antes de guardar...")
        await page.wait_for_timeout(10000)

        print("Guardando rúbrica...")
        try:
            await page.get_by_role("button", name="Guardar rúbrica y dejarla preparada").click(timeout=5000)
        except:
            await page.get_by_role("button", name="Guardar como borrador").click(timeout=5000)

        print("✅ Proceso terminado.")
        await page.wait_for_timeout(5000)
        await browser.close()

asyncio.run(main())
