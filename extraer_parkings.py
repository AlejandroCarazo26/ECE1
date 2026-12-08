"""Extrae del mapa local los aparcamientos públicos (subterráneos o en altura)
que están dentro de la zona efectiva de la ZBEDEP Distrito Centro.

Cada aparcamiento se representa por un punto de parada:
    - su entrada de vehículos (amenity=parking_entrance) si está mapeada, o
    - un punto interior del aparcamiento si no lo está.

Requisitos: pip install osmium geopandas shapely pyproj
Entrada:    osrm-data/madrid-latest.osm.pbf, datos/zbedep_*.geojson
Salida:     datos/parkings_zbe.geojson
"""
import json
from pathlib import Path

import osmium
from shapely.geometry import Point, mapping, shape

from zona import a_grados, a_metros, cargar_zona

MAPA = Path("osrm-data/madrid-latest.osm.pbf")
SALIDA = Path("datos/parkings_zbe.geojson")

TIPOS_VALIDOS = {"underground", "multi-storey"}          # aparcamientos cubiertos
ACCESO_EXCLUIDO = {"private", "no", "permit", "delivery"} # no son de uso público
DIST_ENTRADA_M = 40  # una entrada a menos de 40 m del aparcamiento se considera suya

def es_publico(tags):
    return tags.get("access", "yes") not in ACCESO_EXCLUIDO


def leer_mapa():
    """Devuelve (aparcamientos, entradas) leídos del mapa, en coordenadas UTM."""
    if not MAPA.exists():
        raise SystemExit(f"No se encuentra el mapa {MAPA}")
    print("Leyendo aparcamientos del mapa local (puede tardar un minuto)...")
    geojson = osmium.geom.GeoJSONFactory()
    aparcamientos, entradas = [], []

    procesador = (osmium.FileProcessor(str(MAPA))
                  .with_areas()
                  .with_filter(osmium.filter.KeyFilter("amenity")))
    for obj in procesador:
        amenity = obj.tags.get("amenity")
        if amenity == "parking_entrance" and obj.is_node() and es_publico(obj.tags):
            entradas.append({
                "punto": a_metros(Point(obj.location.lon, obj.location.lat)),
                "nombre": obj.tags.get("name", ""),
            })
        elif (amenity == "parking" and obj.is_area()
              and obj.tags.get("parking") in TIPOS_VALIDOS and es_publico(obj.tags)):
            try:
                geom = shape(json.loads(geojson.create_multipolygon(obj)))
            except RuntimeError:
                continue  # área mal cerrada en OSM
            aparcamientos.append({
                "geom": a_metros(geom),
                "nombre": obj.tags.get("name", "Aparcamiento sin nombre"),
                "tipo": obj.tags.get("parking"),
                "osm": f"{'way' if obj.from_way() else 'relation'}/{obj.orig_id()}",
            })
    print(f"  {len(aparcamientos)} aparcamientos cubiertos públicos y "
          f"{len(entradas)} entradas en todo el mapa")
    return aparcamientos, entradas


def main():
    _, efectiva, _ = cargar_zona()
    aparcamientos, entradas = leer_mapa()

    paradas = []
    for ap in aparcamientos:
        cercanas = [e for e in entradas if ap["geom"].distance(e["punto"]) <= DIST_ENTRADA_M]
        if cercanas:
            punto = min(cercanas, key=lambda e: ap["geom"].distance(e["punto"]))["punto"]
            origen = "entrada"
        else:
            punto = ap["geom"].representative_point()
            origen = "interior"
        if not efectiva.contains(punto):
            continue  # fuera de la zona o con acceso desde una calle de libre circulación
        paradas.append({
            "type": "Feature",
            "geometry": mapping(a_grados(punto)),
            "properties": {"nombre": ap["nombre"], "tipo": ap["tipo"],
                           "punto": origen, "osm": ap["osm"]},
        })

    SALIDA.parent.mkdir(exist_ok=True)
    with open(SALIDA, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": paradas}, f, ensure_ascii=False, indent=1)
    print(f"{len(paradas)} aparcamientos dentro de la ZBEDEP guardados en {SALIDA}")
    for p in paradas:
        pr = p["properties"]
        print(f"  - {pr['nombre']} ({pr['tipo']}, parada en {pr['punto']})")


if __name__ == "__main__":
    main()