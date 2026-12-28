"""Lista los tramos de calle por los que un coche no puede pasar nunca dentro de la M-30:
acceso privado, prohibido o solo carga y descarga, y vías peatonales.

generar_rutas.py usa esta lista para descartar en el momento las rutas que la
verificación rechazaría después (OSRM no distingue «solo destino», que se admite
para llegar a un aparcamiento, de «privado», que no se admite nunca).
Los criterios son los mismos que en verificar_rutas.py.

Requisitos: pip install osmium shapely pyproj
Entrada:    osrm-data/madrid-latest.osm.pbf, datos/m30.geojson
Salida:     datos/aristas_prohibidas.json  (pares de nodos de OSM)
"""
import json
from pathlib import Path

import osmium
from shapely.geometry import Point, shape

from verificar_rutas import tipo_acceso
from zona import a_metros

MAPA = Path("osrm-data/madrid-latest.osm.pbf")
M30 = Path("datos/m30.geojson")
SALIDA = Path("datos/aristas_prohibidas.json")
MARGEN_M = 500  # se incluyen también las calles junto a la M-30


def main():
    for fichero in (MAPA, M30):
        if not fichero.exists():
            raise SystemExit(f"No se encuentra {fichero}")
    with open(M30, encoding="utf-8") as f:
        area = a_metros(shape(json.load(f)["features"][0]["geometry"])).buffer(MARGEN_M)
    minx, miny, maxx, maxy = area.bounds

    print("Leyendo calles del mapa local (puede tardar un minuto)...")
    prohibidas, permitidas = set(), set()
    fp = (osmium.FileProcessor(str(MAPA))
          .with_locations()
          .with_filter(osmium.filter.KeyFilter("highway")))
    for obj in fp:
        if not obj.is_way() or len(obj.nodes) < 2:
            continue
        try:
            p = a_metros(Point(obj.nodes[0].lon, obj.nodes[0].lat))
        except osmium.InvalidLocationError:
            continue
        if not (minx <= p.x <= maxx and miny <= p.y <= maxy) or not area.contains(p):
            continue
        destino = prohibidas if tipo_acceso(obj.tags) == "prohibido" else permitidas
        nodos = [n.ref for n in obj.nodes]
        for u, v in zip(nodos, nodos[1:]):
            destino.add((min(u, v), max(u, v)))

    # Si un tramo lo comparten una vía prohibida y otra permitida, se considera permitido
    prohibidas -= permitidas
    SALIDA.parent.mkdir(exist_ok=True)
    with open(SALIDA, "w", encoding="utf-8") as f:
        json.dump(sorted(prohibidas), f)
    print(f"{len(prohibidas)} tramos prohibidos guardados en {SALIDA}")


if __name__ == "__main__":
    main()