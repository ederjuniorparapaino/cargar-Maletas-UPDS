import asyncio
from playwright.async_api import async_playwright

URL_CURSO = "https://malestasupds.milaulas.com/course/view.php?id=2" 

# (Aquí va tu lista de TAREAS completa, tal como la tenías)
TAREAS = [
    {
        "nombre_actual": "Actividad 01",
        "nuevo_nombre": "Actividad 01 (Grupal) 10 puntos asignados al criterio de verificación #1",
        "nueva_descripcion": "En equipos, analicen la ficha técnica asignada de una turbina con fallas registradas en Santa Cruz: identifiquen el tipo de movimiento presente, calculen variables cinemáticas clave y señalen dónde el modelo teórico diverge del comportamiento real reportado.",
        "puntaje": "10",
        "rubrica": [
            {"titulo": "Identificación y clasificación del tipo de movimiento presente en la turbina analizada", "bajo": "Menciona tipos de movimiento sin relacionarlos con la turbina analizada.", "alto": "Clasifica correctamente el movimiento predominante con justificación aceptable.", "puntos": "4"},
            {"titulo": "Cálculo de variables cinemáticas (desplazamiento, velocidad, aceleración) a partir de los datos de la ficha técnica", "bajo": "Intenta cálculos sin aplicar ecuaciones cinemáticas correctamente.", "alto": "Calcula las variables principales con ecuaciones correctas y unidades coherentes.", "puntos": "3"},
            {"titulo": "Detección y argumentación de discrepancias entre el modelo cinemático teórico y el comportamiento real reportado", "bajo": "Señala diferencias superficiales sin argumentación técnica ni física.", "alto": "Detecta discrepancias relevantes y las vincula con variables cinemáticas del caso.", "puntos": "3"}
        ]
    },
    # ... AQUI DEBES PEGAR LAS DEMAS ACTIVIDADES (02, 03, etc.) ...
]

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=800)
        context = await browser.new_context(storage_state="sesion_moodle.json")
        page = await context.new_page()

        print("Abriendo el curso...")
        await page.goto(URL_CURSO)
        await page.wait_for_timeout(3000)

        for tarea in TAREAS:
            print(f"\n=============================================")
            print(f"PROCESANDO: {tarea['nombre_actual']}")
            print(f"=============================================")
            
            try:
                # 1. Entrar a la tarea
                enlace_tarea = page.get_by_role("link", name=tarea['nombre_actual']).first
                if await enlace_tarea.count() == 0:
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    await page.wait_for_timeout(1000)
                
                await enlace_tarea.click()
                await page.wait_for_timeout(3000)

                # 2. Entrar a Configuración (Nombre, Descripción y Puntaje)
                print(" -> Entrando a 'Configuración'...")
                await page.get_by_text("Configuración", exact=True).first.click(timeout=10000)
                await page.wait_for_timeout(3000)

                print(" -> Escribiendo Nombre y Puntaje...")
                await page.get_by_label("Nombre de la tarea").fill(tarea['nuevo_nombre'])
                
                # Verificamos que la calificación máxima se escriba correctamente
                try:
                    await page.get_by_label("Calificación máxima").fill(tarea['puntaje'])
                except:
                    print(" ⚠️ No se encontró el campo de calificación a simple vista.")

                print(" -> Escribiendo Descripción...")
                frame = page.frame_locator('iframe[id^="id_introeditor"]')
                await frame.locator("body").click()
                await frame.locator("body").fill(tarea['nueva_descripcion'])

                print(" -> Guardando ajustes...")
                try:
                    await page.get_by_role("button", name="Guardar cambios y mostrar").click(timeout=5000)
                except:
                    await page.get_by_role("button", name="Guardar cambios y regresar al curso").click(timeout=5000)
                
                await page.wait_for_timeout(3000)

                # 3. Ir a Calificación Avanzada (Rúbrica)
                print(" -> Entrando a 'Calificación avanzada'...")
                await page.get_by_text("Calificación avanzada", exact=True).first.click(timeout=10000)
                await page.wait_for_timeout(3000)

                # 4. VERIFICACIÓN INTELIGENTE DE LA RÚBRICA
                print(" -> Verificando si la rúbrica ya existe...")
                
                # Buscamos el botón de crear rúbrica. Si no está, es porque ya existe.
                boton_crear = page.get_by_role("button", name="Definir nueva rúbrica desde cero")
                
                if await boton_crear.count() == 0:
                    print(" ✅ La rúbrica ya está creada. Saltando este paso.")
                else:
                    print(" -> Creando Rúbrica desde cero...")
                    await boton_crear.click()
                    await page.wait_for_timeout(3000)

                    print(" -> Rellenando los criterios de la rúbrica...")
                    for i, criterio in enumerate(tarea['rubrica']):
                        await page.locator(f'input[name="rubric[criteria][{i}][description]"]').fill(criterio['titulo'])
                        await page.locator(f'textarea[name="rubric[criteria][{i}][levels][0][definition]"]').fill(criterio['bajo'])
                        await page.locator(f'textarea[name="rubric[criteria][{i}][levels][3][definition]"]').fill(criterio['alto'])
                        await page.locator(f'input[name="rubric[criteria][{i}][levels][3][score]"]').fill(criterio['puntos'])

                    print(" -> Guardando rúbrica...")
                    try:
                        await page.get_by_role("button", name="Guardar rúbrica y dejarla preparada").click(timeout=5000)
                    except:
                        await page.get_by_role("button", name="Guardar como borrador").click(timeout=5000)

                print(f"✅ {tarea['nombre_actual']} completada.")
                await page.wait_for_timeout(2000)

            except Exception as e:
                print(f"❌ ERROR en {tarea['nombre_actual']}: {e}")
                await page.goto(URL_CURSO)
                await page.wait_for_timeout(3000)

        print("\n🎉 PROCESO FINALIZADO.")
        await browser.close()

asyncio.run(main())