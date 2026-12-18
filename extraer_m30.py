"""Obtiene el polígono del interior de la M-30 a partir del mapa local de OpenStreetMap.

Toma todas las vías con ref=M-30, las une y se queda con el hueco interior del anillo
que forman. Ese polígono limita dónde pueden empezar y acabar las rutas de prueba.

Requisitos: pip install osmium shapely pyproj
Entrada:    osrm-data/madrid-latest.osm.pbf
Salida:     datos/m30.geojson
"""
import json
from pathlib import Path

import osmium
from shapely.geometry import LineString, Polygon, mapping
from shapely.ops import unary_union

from zona import a_grados, a_metros

MAPA = Path("osrm-data/madrid-latest.osm.pbf")
SALIDA = Path("datos/m30.geojson")
REFS_M30 = {"M-30", "M30"}
ANCHOS_PRUEBA_M = (40, 80, 150, 250)  # tolerancia para cerrar huecos entre tramos
AREA_MIN_KM2 = 30                      # el interior real ronda los 55 km²


def leer_tramos():
    print("Leyendo la M-30 del mapa local...")
    tramos = []
    fp = (osmium.FileProcessor(str(MAPA))
          .with_locations()
          .with_filter(osmium.filter.KeyFilter("ref")))
    for obj in fp:
        if obj.is_way() and obj.tags.get("ref") in REFS_M30 and "highway" in obj.tags:
            try:
                pts = [(n.lon, n.lat) for n in obj.nodes]
            except osmium.InvalidLocationError:
                continue
            if len(pts) > 1:
                tramos.append(a_metros(LineString(pts)))
    print(f"  {len(tramos)} tramos con ref=M-30")
    return unary_union(tramos)


def interior_del_anillo(lineas):
    for ancho in ANCHOS_PRUEBA_M:
        anillo = lineas.buffer(ancho)
        partes = getattr(anillo, "geoms", [anillo])
        huecos = [Polygon(h) for p in partes for h in p.interiors]
        if huecos:
            mayor = max(huecos, key=lambda p: p.area)
            if mayor.area / 1e6 >= AREA_MIN_KM2:
                # se devuelve el margen para llegar aproximadamente al eje de la vía
                return mayor.buffer(ancho)
    raise SystemExit("No se ha podido cerrar el anillo de la M-30")


def main():
    if not MAPA.exists():
        raise SystemExit(f"No se encuentra el mapa {MAPA}")
    interior = interior_del_anillo(leer_tramos()).simplify(10)
    print(f"Interior de la M-30: {interior.area / 1e6:.1f} km²")
    SALIDA.parent.mkdir(exist_ok=True)
    with open(SALIDA, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": [{
            "type": "Feature",
            "properties": {"nombre": "Interior de la M-30",
                           "fuente": "© colaboradores de OpenStreetMap (ref=M-30)"},
            "geometry": mapping(a_grados(interior)),
        }]}, f, ensure_ascii=False)
    print(f"Guardado en {SALIDA}")


if __name__ == "__main__":
    main()
