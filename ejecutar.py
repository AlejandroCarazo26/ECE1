"""Lanza todo el proceso desde PyCharm con un solo clic (Run 'ejecutar').

Pasos:
    1. Arranca OSRM en Docker (docker compose up -d) y espera a que responda.
       Docker Desktop tiene que estar abierto.
    2. Ejecuta convertir_zbe.py, extraer_parkings.py, extraer_m30.py y extraer_accesos.py
       solo si falta su salida
       (pon REHACER_DATOS = True para repetirlos siempre).
    3. Ejecuta generar_rutas.py y después verificar_rutas.py.
    4. Sirve la carpeta del proyecto en http://localhost:8000 y abre el mapa
       en el navegador. Para terminar, pulsa el botón Stop de PyCharm.
"""
import functools
import http.server
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parent
OSRM_URL = "http://localhost:5000"
PUERTO_MAPA = 8000
REHACER_DATOS = False  # True: vuelve a convertir la zona y extraer los aparcamientos

PASOS_DATOS = [
    ("convertir_zbe.py", [RAIZ / "datos/zbedep_perimetro.geojson",
                          RAIZ / "datos/zbedep_libre_circulacion.geojson"]),
    ("extraer_parkings.py", [RAIZ / "datos/parkings_zbe.geojson"]),
    ("extraer_m30.py", [RAIZ / "datos/m30.geojson"]),
    ("extraer_accesos.py", [RAIZ / "datos/aristas_prohibidas.json"]),
]


def arrancar_osrm(espera_max_s=90):
    print("Arrancando OSRM en Docker...")
    try:
        subprocess.run(["docker", "compose", "up", "-d"], cwd=RAIZ, check=True)
    except FileNotFoundError:
        sys.exit("No se encuentra 'docker'. ¿Está instalado Docker Desktop?")
    except subprocess.CalledProcessError:
        sys.exit("Falló 'docker compose up -d'. ¿Está abierto Docker Desktop?")

    prueba = f"{OSRM_URL}/route/v1/driving/-3.6858,40.3896;-3.7036,40.4119"
    inicio = time.time()
    while time.time() - inicio < espera_max_s:
        try:
            if requests.get(prueba, timeout=3).json().get("code") == "Ok":
                print("OSRM listo.")
                return
        except (requests.RequestException, ValueError):
            pass
        time.sleep(2)
    sys.exit("OSRM no responde. Revisa el log con: docker logs osrm-madrid")


def ejecutar(script):
    print(f"\n=== {script} ===")
    subprocess.run([sys.executable, script], cwd=RAIZ, check=True)


def servir_mapa():
    manejador = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(RAIZ))
    url = f"http://localhost:{PUERTO_MAPA}/rutas/mapa_rutas.html"
    with http.server.ThreadingHTTPServer(("localhost", PUERTO_MAPA), manejador) as servidor:
        print(f"\nMapa en {url}  (pulsa Stop en PyCharm para terminar)")
        webbrowser.open(url)
        try:
            servidor.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    arrancar_osrm()
    for script, salidas in PASOS_DATOS:
        if REHACER_DATOS or not all(p.exists() for p in salidas):
            ejecutar(script)
        else:
            print(f"Se omite {script}: sus datos ya existen")
    ejecutar("generar_rutas.py")
    try:
        ejecutar("verificar_rutas.py")
    except subprocess.CalledProcessError:
        print("\n¡Atención! Hay rutas que no superan la verificación (ver rutas/verificacion.csv)")
    servir_mapa()


if __name__ == "__main__":
    main()