from flask import Flask, render_template, request, jsonify
import subprocess
import os
import sys

app = Flask(__name__, template_folder='.')

# 1. Servir tu página HTML original intacta
@app.route('/')
def index():
    # Flask buscará el archivo index.html en la misma carpeta
    return render_template('index.html')

# 2. Ruta que se activa cuando haces clic en "Subir a Moodle"
@app.route('/ejecutar-moodle', methods=['POST'])
def ejecutar_moodle():
    datos = request.json
    id_curso = datos.get('id_curso', '2') # Por defecto el 2 (Física)
    
    try:
        directorio_actual = os.path.dirname(os.path.abspath(__file__))
        ruta_script = os.path.join(directorio_actual, "editar_tareas_completo.py")
        
        # Ejecutamos Playwright en segundo plano
        proceso = subprocess.Popen(
            [sys.executable, ruta_script, id_curso],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            encoding='utf-8',
            errors='replace',
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}
        )
        
        # Esperamos a que termine (esto puede tardar unos minutos)
        salida, _ = proceso.communicate()
        
        if proceso.returncode == 0:
            return jsonify({"status": "success", "message": "¡Maleta subida con éxito a Moodle!"})
        else:
            return jsonify({"status": "error", "message": f"Error en el script:\n{salida}"})
            
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})

if __name__ == '__main__':
    print(" Servidor iniciado en http://127.0.0.1:5000")
    app.run(debug=False, port=5000)