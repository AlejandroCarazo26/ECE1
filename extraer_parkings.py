"""
Selecciona los aparcamientos públicos oficiales que están dentro de la zona efectiva
de la ZBEDEP Distrito Centro. Son las paradas posibles de las rutas de prueba.

Fuente: catálogo «Aparcamientos públicos municipales» del Portal de Datos Abiertos del
Ayuntamiento de Madrid (datos.madrid.es, licencia CC BY 4.0). Sustituye a la versión
anterior, que los sacaba de OpenStreetMap e incluía garajes privados.

Notas:
    - Las coordenadas del catálogo son las de la dirección del aparcamiento, no las de
      su rampa de entrada. generar_rutas.py admite que OSRM ajuste la parada hasta
      MAX_AJUSTE_PARKING metros, y verificar_rutas.py comprueba que quede dentro de la zona.
    - Se descartan los que están sobre el propio perímetro (p. ej. Plaza de España):
      se llega a ellos sin entrar en la zona, así que no sirven para el escenario.

Requisitos: pip install shapely pyproj geopandas
Entrada:    datos/202625-3-aparcamientos-publicos-csv.csv, datos/zbedep_*.geojson
Salida:     datos/parkings_zbe.geojson

"""


import csv
import json
import re

from pathlib import Path
from shapely.geometry import Point, mapping
from zona import a_metros, cargar_zona

CATALOGO = Path("datos/202625-3-aparcamientos-publicos-csv.csv")
SALIDA = Path("datos/parkings_zbe.geojson")
FUENTE = "Ayuntamiento de Madrid, Portal de Datos Abiertos (CC BY 4.0)"

def plazas_publicas(descripcion):
    """Número de plazas de uso público, si la descripción lo indica."""
    texto = " ".join(descripcion.split())
    for patron in (r"(\d+)\s+públicas", r"(\d+)\s+Rotacionales", r"rotación:\s*(\d+)", r"Plazas(?: Totales)?:\s*(\d+)"):
        m = re.search(patron, texto, re.IGNORECASE)
        if m:
            return int(m.group(1))
    return None

def leer_catalogo():
    if not CATALOGO.exists():
        raise SystemExit(f"No se encuentra {CATALOGO}. Descárgalo de datos.madrid.es")
    with open(CATALOGO, encoding="latin-1", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))

def main():
    _, efectiva, _ = cargar_zona()
    filas = leer_catalogo()
    paradas, sin_coord, fuera = [], [], 0
    for fila in filas:
        try:
            lon, lat = float(fila["LONGITUD"]), float(fila["LATITUD"])
        except ValueError:
            sin_coord.append(fila["NOMBRE"])
            continue
        if not efectiva.contains(a_metros(Point(lon, lat))):
            fuera += 1
            continue
        direccion = " ".join(x for x in (fila["CLASE-VIAL"].title(), fila["NOMBRE-VIA"].title(),
                                         fila["NUM"]) if x)

        paradas.append({
            "type": "Feature",
            "geometry": mapping(Point(lon, lat)),
            "properties": {
                "nombre": re.sub(r"^Aparcamiento (mixto|público)\.\s*", "", fila["NOMBRE"]).strip(),
                "id_catalogo": fila["PK"],
                "direccion": direccion,
                "plazas_publicas": plazas_publicas(fila["DESCRIPCION"]),
                "tipo": "mixto" if "mixto" in fila["NOMBRE"].lower() else "público",
                "fuente": FUENTE,
            },
        })

    SALIDA.parent.mkdir(exist_ok=True)

    with open(SALIDA, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": paradas}, f,
                  ensure_ascii=False, indent=1)

    print(f"{len(filas)} aparcamientos en el catálogo: {len(paradas)} dentro de la zona efectiva, "
          f"{fuera} fuera, {len(sin_coord)} sin coordenadas")
    for nombre in sin_coord:
        print(f"  sin coordenadas: {nombre}")
    for p in paradas:
        pr = p["properties"]
        print(f"  - {pr['nombre']} ({pr['direccion']}), {pr['plazas_publicas']} plazas públicas")

    print(f"Guardado en {SALIDA}")



if __name__ == "__main__":
    main()
