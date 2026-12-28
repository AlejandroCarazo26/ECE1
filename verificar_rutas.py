"""Verifica automáticamente que las rutas generadas son legales y cumplen el escenario.

Comprobaciones por ruta (cada una independiente de OSRM, contra el mapa de OSM):
    1. origen_destino   A y B están fuera de la zona efectiva y dentro de la M-30
    2. entra_en_zona    la ruta recorre la zona efectiva
    3. parada           la ida termina donde empieza la vuelta, dentro de la zona
                        y a menos de MAX_DIST_PARKING del aparcamiento
    4. vias_existentes  cada par de nodos consecutivos es un tramo de una vía de OSM
    5. sentido          ningún tramo se recorre en contra de una calle de sentido único
    6. acceso           ninguna vía tiene el acceso prohibido a coches
                        ni es peatonal (pedestrian, footway, path, steps, cycleway...).
                        Las de acceso restringido a destino o con permiso (destination,
                        permit) solo se admiten a menos de ACCESO_PARKING_M del aparcamiento:
                        llegar a un aparcamiento público es un destino autorizado
    7. giros            no se incumple ninguna restricción de giro de OSM
                        (relaciones type=restriction con nodo «via»)
    8. cambio_sentido   no hay cambios de sentido (A -> B -> A)
    9. correcciones     no se usa ninguna maniobra de osrm-data/giros_prohibidos.csv

Entrada: rutas/rutas.geojson, osrm-data/madrid-latest.osm.pbf, datos/*.geojson
Salida:  rutas/verificacion.csv (una fila por ruta) y resumen por consola.
         Devuelve código 1 si alguna ruta no supera todas las comprobaciones.
"""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

import osmium
from shapely.geometry import LineString, Point, shape

from zona import a_metros, cargar_zona

RUTAS = Path("rutas/rutas.geojson")
MAPA = Path("osrm-data/madrid-latest.osm.pbf")
M30 = Path("datos/m30.geojson")
GIROS = Path("osrm-data/giros_prohibidos.csv")
INFORME = Path("rutas/verificacion.csv")

MAX_DIST_PARKING = 60   # m entre el punto de parada y el aparcamiento
MAX_HUECO_PARADA = 5    # m entre el final de la ida y el inicio de la vuelta
ACCESO_PROHIBIDO = {"no", "private", "delivery", "customers"}
ACCESO_SOLO_DESTINO = {"destination", "permit"}
ACCESO_PARKING_M = 400  # igual que en generar_rutas.py
VIAS_NO_COCHES = {"pedestrian", "footway", "path", "steps", "cycleway", "bridleway",
                  "corridor", "platform", "construction", "proposed"}
COMPROBACIONES = ["origen_destino", "entra_en_zona", "parada", "vias_existentes",
                  "sentido", "acceso", "giros", "cambio_sentido", "correcciones"]


# ---------------- Mapa de OSM ----------------
def es_sentido_unico(tags):
    """+1 sentido del dibujo, -1 sentido contrario, 0 doble sentido."""
    ow = tags.get("oneway", "")
    if ow in ("yes", "true", "1"):
        return 1
    if ow == "-1":
        return -1
    if ow == "no":
        return 0
    if tags.get("junction") in ("roundabout", "circular") or tags.get("highway") in (
            "motorway", "motorway_link"):
        return 1
    return 0


def tipo_acceso(tags):
    """'libre', 'destino' (solo para ir a un destino de esa calle) o 'prohibido'."""
    if tags.get("highway") in VIAS_NO_COCHES:
        return "prohibido"
    for clave in ("motorcar", "motor_vehicle", "vehicle", "access"):
        if clave in tags:
            if tags[clave] in ACCESO_PROHIBIDO:
                return "prohibido"
            if tags[clave] in ACCESO_SOLO_DESTINO:
                return "destino"
            return "libre"
    return "libre"


def leer_mapa(nodos_ruta):
    """Vías y restricciones de giro de OSM que tocan algún nodo de las rutas."""
    print("Leyendo vías y restricciones del mapa local (puede tardar un minuto)...")
    aristas = defaultdict(list)   # (u, v) -> [(id_via, permitido_u_a_v, tipo_acceso)]
    restricciones = defaultdict(list)  # nodo via -> [(tipo, via_desde, via_hacia, id)]
    fp = osmium.FileProcessor(str(MAPA), osmium.osm.WAY | osmium.osm.RELATION)
    for obj in fp:
        if obj.is_way():
            if "highway" not in obj.tags:
                continue
            nodos = [n.ref for n in obj.nodes]
            if not nodos_ruta.intersection(nodos):
                continue
            sentido = es_sentido_unico(obj.tags)
            acceso = tipo_acceso(obj.tags)
            for u, v in zip(nodos, nodos[1:]):
                aristas[(u, v)].append((obj.id, sentido >= 0, acceso))
                aristas[(v, u)].append((obj.id, sentido <= 0, acceso))
        elif obj.is_relation() and obj.tags.get("type") == "restriction":
            tipo = obj.tags.get("restriction") or obj.tags.get("restriction:motorcar")
            if not tipo:
                continue
            desde = [m.ref for m in obj.members if m.role == "from" and m.type == "w"]
            via = [m.ref for m in obj.members if m.role == "via" and m.type == "n"]
            hacia = [m.ref for m in obj.members if m.role == "to" and m.type == "w"]
            if len(desde) == 1 and len(via) == 1 and len(hacia) == 1 and via[0] in nodos_ruta:
                restricciones[via[0]].append((tipo, desde[0], hacia[0], obj.id))
    print(f"  {len(aristas) // 2} tramos de vía y "
          f"{sum(map(len, restricciones.values()))} restricciones de giro relevantes")
    return aristas, restricciones


def leer_correcciones():
    if not GIROS.exists():
        return set()
    with open(GIROS, newline="") as f:
        return {tuple(int(x) for x in fila[:3]) for fila in csv.reader(f) if fila}


# ---------------- Comprobaciones ----------------
def cerca_del_parking(distancias, parking_al_final):
    """Para cada arista del tramo, True si está a menos de ACCESO_PARKING_M del aparcamiento."""
    if not distancias:  # rutas antiguas sin distancias: criterio estricto
        return None
    total, acumulado, cerca = sum(distancias), 0.0, []
    for d in distancias:
        inicio, acumulado = acumulado, acumulado + d
        cerca.append(inicio >= total - ACCESO_PARKING_M if parking_al_final
                     else acumulado <= ACCESO_PARKING_M)
    return cerca


def revisar_nodos(nodos, aristas, restricciones, correcciones, cerca=None):
    """Comprobaciones 4-9 sobre la secuencia de nodos de un tramo."""
    fallos = defaultdict(list)
    vias = []  # vía usada en cada arista
    for k, (u, v) in enumerate(zip(nodos, nodos[1:])):
        candidatas = aristas.get((u, v))
        if not candidatas:
            fallos["vias_existentes"].append(f"{u}->{v}")
            vias.append(None)
            continue
        permitidas = [c for c in candidatas if c[1]]
        if not permitidas:
            fallos["sentido"].append(f"vía {candidatas[0][0]} ({u}->{v})")
            permitidas = candidatas
        accesos = {c[2] for c in permitidas}
        if "libre" not in accesos:
            junto_al_parking = cerca is not None and k < len(cerca) and cerca[k]
            if "destino" not in accesos or not junto_al_parking:
                fallos["acceso"].append(f"vía {permitidas[0][0]}")
        vias.append({c[0] for c in permitidas})

    for i in range(1, len(nodos) - 1):
        a, b, c = nodos[i - 1], nodos[i], nodos[i + 1]
        if a == c:
            fallos["cambio_sentido"].append(f"nodo {b}")
        if (a, b, c) in correcciones:
            fallos["correcciones"].append(f"{a}->{b}->{c}")
        v_desde, v_hacia = vias[i - 1], vias[i]
        if not v_desde or not v_hacia:
            continue
        for tipo, desde, hacia, rid in restricciones.get(b, []):
            if desde not in v_desde:
                continue
            if tipo.startswith("no_") and hacia in v_hacia:
                fallos["giros"].append(f"{tipo} (relación {rid}) en nodo {b}")
            elif tipo.startswith("only_") and hacia not in v_hacia:
                fallos["giros"].append(f"{tipo} (relación {rid}) en nodo {b}")
    return fallos


def revisar_ruta(props, efectiva, m30, aristas, restricciones, correcciones):
    fallos = defaultdict(list)
    ida, vuelta = props["tramos"]["ida"], props["tramos"]["vuelta"]

    # 1. Origen y destino
    for nombre, lonlat in (("origen", props["origen"]), ("destino", props["destino"])):
        p = a_metros(Point(lonlat))
        if efectiva.contains(p):
            fallos["origen_destino"].append(f"{nombre} dentro de la zona")
        if m30 is not None and not m30.contains(p):
            fallos["origen_destino"].append(f"{nombre} fuera de la M-30")

    # 2. Entra en la zona
    linea = a_metros(LineString(ida["geometria"] + vuelta["geometria"]))
    if not linea.intersects(efectiva):
        fallos["entra_en_zona"].append("no entra en la zona efectiva")

    # 3. Parada en el aparcamiento
    fin_ida, ini_vuelta = a_metros(Point(ida["fin"])), a_metros(Point(vuelta["inicio"]))
    parking = a_metros(Point(props["parking"]["lon"], props["parking"]["lat"]))
    if fin_ida.distance(ini_vuelta) > MAX_HUECO_PARADA:
        fallos["parada"].append("la vuelta no empieza donde acaba la ida")
    if not efectiva.contains(fin_ida):
        fallos["parada"].append("la parada está fuera de la zona efectiva")
    if fin_ida.distance(parking) > MAX_DIST_PARKING:
        fallos["parada"].append(f"parada a {fin_ida.distance(parking):.0f} m del aparcamiento")

    # 4-9. Cada tramo por separado: la unión en el aparcamiento no es un giro
    for nombre, nodos in zip(("ida", "vuelta"), props["nodos_osm"]):
        cerca = cerca_del_parking(props["tramos"][nombre].get("distancias_m"),
                                  parking_al_final=(nombre == "ida"))
        for clave, lista in revisar_nodos(nodos, aristas, restricciones, correcciones,
                                          cerca).items():
            fallos[clave].extend(lista)
    return fallos


def main():
    if not RUTAS.exists():
        raise SystemExit(f"No existe {RUTAS}. Ejecuta antes generar_rutas.py")
    with open(RUTAS, encoding="utf-8") as f:
        rutas = json.load(f)["features"]
    _, efectiva, _ = cargar_zona()
    m30 = None
    if M30.exists():
        with open(M30, encoding="utf-8") as f:
            m30 = a_metros(shape(json.load(f)["features"][0]["geometry"]))
    else:
        print(f"Aviso: no existe {M30}; no se comprueba que A y B estén dentro de la M-30")

    nodos_ruta = {n for r in rutas for tramo in r["properties"]["nodos_osm"] for n in tramo}
    aristas, restricciones = leer_mapa(nodos_ruta)
    correcciones = leer_correcciones()

    filas, n_ok = [], 0
    for r in rutas:
        props = r["properties"]
        fallos = revisar_ruta(props, efectiva, m30, aristas, restricciones, correcciones)
        ok = not fallos
        n_ok += ok
        filas.append({"ruta": props["id"], "valida": "sí" if ok else "no",
                      **{c: "ok" if c not in fallos else "; ".join(fallos[c][:3])
                         for c in COMPROBACIONES}})
        estado = "OK" if ok else "FALLA: " + ", ".join(fallos)
        print(f"Ruta {props['id']:>3}: {estado}")

    INFORME.parent.mkdir(exist_ok=True)
    with open(INFORME, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["ruta", "valida", *COMPROBACIONES], delimiter=";")
        w.writeheader()
        w.writerows(filas)
    print(f"\n{n_ok} de {len(rutas)} rutas superan todas las comprobaciones")
    print(f"Detalle en {INFORME}")
    sys.exit(0 if n_ok == len(rutas) else 1)


if __name__ == "__main__":
    main()