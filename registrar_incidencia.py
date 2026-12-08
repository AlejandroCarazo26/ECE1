"""Registra una maniobra ilegal detectada en una ruta y genera su corrección para OSRM.

Uso (ejemplo):
    python registrar_incidencia.py --ruta 3 --lat 40.40123 --lon -3.71234 ^
        --tipo cambio_sentido --descripcion "Señal R-308 (prohibido girar izq. y cambio de sentido)"

Qué hace:
    1. Lee del mapa local las coordenadas de los nodos de la ruta y elige el más cercano al punto indicado.
    2. Toma el nodo anterior y el siguiente de la ruta: esa terna (desde, vía, hacia) es la maniobra ilegal.
    3. Añade la terna a osrm-data/giros_prohibidos.csv (formato que lee osrm-customize, SIN cabecera).
    4. Añade una fila a incidencias.csv (registro para la memoria, CON cabecera).

Requisitos: rutas/rutas.geojson generado por generar_rutas.py y el mapa local
osrm-data/madrid-latest.osm.pbf. Funciona sin internet (pip install osmium).
"""
import argparse
import csv
import json
import math
from datetime import date
from pathlib import Path

import osmium

RUTAS = Path("rutas/rutas.geojson")
GIROS = Path("osrm-data/giros_prohibidos.csv")
INCIDENCIAS = Path("incidencias.csv")
MAPA = Path("osrm-data/madrid-latest.osm.pbf")

PENALIZACION_S = 1800  # 30 min: en la práctica, OSRM nunca elegirá esa maniobra
RADIO_M = 30           # radio de búsqueda alrededor del punto indicado

CABECERA = ["id", "fecha", "ruta", "lat", "lon", "tipo", "descripcion", "causa",
            "nodo_desde", "nodo_via", "nodo_hacia", "correccion", "reportado_osm"]


def distancia_m(lat1, lon1, lat2, lon2):
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6371000 * math.hypot(x, y)


def cargar_ruta(id_ruta):
    """Lista de tramos de la ruta; cada tramo es una lista de nodos de OSM."""
    with open(RUTAS, encoding="utf-8") as f:
        for feat in json.load(f)["features"]:
            if feat["properties"]["id"] == id_ruta:
                nodos = feat["properties"]["nodos_osm"]
                # compatibilidad con rutas antiguas (una sola lista de nodos)
                return nodos if nodos and isinstance(nodos[0], list) else [nodos]
    raise SystemExit(f"No existe la ruta {id_ruta} en {RUTAS}")


def coordenadas_nodos(ids):
    """Coordenadas (lat, lon) de los nodos indicados, leídas del mapa local."""
    if not MAPA.exists():
        raise SystemExit(f"No se encuentra el mapa {MAPA}")
    print("Leyendo coordenadas del mapa local (puede tardar unos segundos)...")
    coords = {}
    fp = osmium.FileProcessor(str(MAPA), osmium.osm.NODE).with_filter(osmium.filter.IdFilter(ids))
    for obj in fp:
        if obj.is_node():
            coords[obj.id] = (obj.location.lat, obj.location.lon)
    return coords


def localizar_maniobra(tramos, lat, lon):
    coords = coordenadas_nodos({n for t in tramos for n in t})
    candidatos = [
        (distancia_m(lat, lon, *coords[n]), t, i)
        for t, nodos in enumerate(tramos)
        for i, n in enumerate(nodos)
        if n in coords and 0 < i < len(nodos) - 1
    ]
    if not candidatos:
        raise SystemExit("No se han podido leer los nodos de la ruta del mapa local.")
    dist, t, i = min(candidatos)
    if dist > RADIO_M:
        raise SystemExit(f"El nodo más cercano de la ruta está a {dist:.0f} m (máximo {RADIO_M} m). "
                         "¿Es la ruta correcta? Revisa las coordenadas o aumenta RADIO_M.")
    nodos = tramos[t]
    print(f"Cruce encontrado a {dist:.1f} m del punto indicado (nodo {nodos[i]})")
    return nodos[i - 1], nodos[i], nodos[i + 1]


def registrar(args, desde="", via="", hacia="", correccion="penalizacion_giro_osrm"):
    """Añade una fila a incidencias.csv (registro para la memoria, con cabecera)."""
    nuevo = not INCIDENCIAS.exists()
    n_filas = 0 if nuevo else sum(1 for _ in open(INCIDENCIAS, encoding="utf-8")) - 1
    with open(INCIDENCIAS, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if nuevo:
            w.writerow(CABECERA)
        w.writerow([n_filas + 1, date.today().isoformat(), args.ruta, args.lat, args.lon,
                    args.tipo, args.descripcion, args.causa, desde, via, hacia,
                    correccion, "no"])
    print(f"Registrada incidencia {n_filas + 1} en {INCIDENCIAS}")


def guardar(args, desde, via, hacia):
    # 1) Corrección para OSRM (sin cabecera, sin duplicados)
    GIROS.parent.mkdir(exist_ok=True)
    existentes = set()
    if GIROS.exists():
        with open(GIROS, newline="") as f:
            existentes = {tuple(fila[:3]) for fila in csv.reader(f) if fila}
    terna = (str(desde), str(via), str(hacia))
    if terna in existentes:
        print("Esa maniobra ya estaba en giros_prohibidos.csv")
    else:
        with open(GIROS, "a", newline="") as f:
            csv.writer(f).writerow([desde, via, hacia, PENALIZACION_S, PENALIZACION_S])
        print(f"Añadido a {GIROS}: {desde} -> {via} -> {hacia}")

    # 2) Registro de incidencias
    registrar(args, desde, via, hacia)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--ruta", type=int, required=True, help="id de la ruta en rutas.geojson")
    p.add_argument("--lat", type=float, required=True, help="latitud del cruce")
    p.add_argument("--lon", type=float, required=True, help="longitud del cruce")
    p.add_argument("--tipo", required=True,
                   choices=["cambio_sentido", "giro_izquierda", "giro_derecha", "contrasentido", "otro"])
    p.add_argument("--descripcion", default="", help="qué señal o norma se incumple")
    p.add_argument("--causa", default="restriccion_ausente_en_osm",
                   help="por defecto: restriccion_ausente_en_osm")
    p.add_argument("--solo-registro", action="store_true",
                   help="solo anota la incidencia en incidencias.csv (sin buscar nodos ni "
                        "tocar giros_prohibidos.csv); útil si la ruta ya no existe")
    p.add_argument("--correccion", default="filtro_cambio_sentido",
                   help="corrección aplicada, solo con --solo-registro")
    args = p.parse_args()

    if args.solo_registro:
        registrar(args, correccion=args.correccion)
        return

    tramos = cargar_ruta(args.ruta)
    desde, via, hacia = localizar_maniobra(tramos, args.lat, args.lon)
    guardar(args, desde, via, hacia)
    print("\nAplica la corrección con los comandos de osrm-customize (ver instrucciones).")


if __name__ == "__main__":
    main()