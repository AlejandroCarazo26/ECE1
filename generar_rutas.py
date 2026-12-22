"""Genera rutas aleatorias legales (OSRM) que entran en la ZBEDEP Distrito Centro,
paran en un aparcamiento público de dentro de la zona y vuelven a salir.

Cada ruta tiene dos tramos calculados por separado:
    ida:     A (fuera de la zona)  ->  P (aparcamiento dentro de la zona)
    vuelta:  P                      ->  B (fuera de la zona)
Así el coche sale del aparcamiento en el sentido que permita la calle, sin
cambios de sentido artificiales en el punto de parada.

Requisitos:
    - OSRM levantado en http://localhost:5000 (docker compose up -d)
    - datos/zbedep_perimetro.geojson y datos/zbedep_libre_circulacion.geojson (convertir_zbe.py)
    - datos/parkings_zbe.geojson (extraer_parkings.py)
    - zona.py en la misma carpeta
    - pip install requests shapely geopandas folium pyproj

Salida:
    rutas/rutas.geojson   -> rutas con geometría, tiempos y nodos de OSM por tramo
    rutas/mapa_rutas.html -> mapa para revisarlas visualmente
"""
import json
import random
from pathlib import Path

import folium
import requests
from folium.plugins import PolyLineTextPath
from shapely.geometry import LineString, Point, box, mapping, shape

from zona import CALLES_LIBRES, PERIMETRO, a_grados, a_metros, cargar_zona

#Config:
OSRM_URL = "http://localhost:5000"
PARKINGS = Path("datos/parkings_zbe.geojson")
SALIDA = Path("rutas")

N_RUTAS = 200        # rutas a generar
SEMILLA = 42        # misma semilla = mismas rutas (reproducible)
DIST_MIN_ZBE = 300      # A y B a más de 300 m del perímetro...
DIST_MAX_ZBE = 3000     # ...y a menos de 3 km
DIST_MIN_AB = 1500      # A y B separados al menos 1,5 km
MAX_AJUSTE_PARKING = 60     # OSRM no puede mover la parada más de 60 m del aparcamiento
ESTANCIA_MIN = (30, 180)    # minutos aparcado (aleatorio entre ambos valores)

# Interior de la M-30 (extraer_m30.py). Si no existe, se usa un rectángulo aproximado.
M30 = Path("datos/m30.geojson")
M30_BBOX = (-3.722, 40.388, -3.666, 40.465)  # (lon_min, lat_min, lon_max, lat_max)

COLORES = ["blue", "purple", "orange", "cadetblue", "darkred",
           "black", "darkblue", "pink", "gray", "lightred"]



def a_lonlat(p):
    """Punto en metros -> tupla (lon, lat)."""
    q = a_grados(p)
    return (q.x, q.y)


# ---------------- Utilidades ----------------
def punto_aleatorio(area):
    minx, miny, maxx, maxy = area.bounds
    while True:
        p = Point(random.uniform(minx, maxx), random.uniform(miny, maxy))
        if area.contains(p):
            return p


def cargar_m30():
    if M30.exists():
        with open(M30, encoding="utf-8") as f:
            return a_metros(shape(json.load(f)["features"][0]["geometry"]))
    print(f"Aviso: no existe {M30}; se usa un rectángulo aproximado (ejecuta extraer_m30.py)")
    return a_metros(box(*M30_BBOX))


def cargar_parkings(efectiva):
    if not PARKINGS.exists():
        raise SystemExit(f"No existe {PARKINGS}. Ejecuta antes extraer_parkings.py")
    with open(PARKINGS, encoding="utf-8") as f:
        feats = json.load(f)["features"]
    parkings = []
    for feat in feats:
        lon, lat = feat["geometry"]["coordinates"]
        if efectiva.contains(a_metros(Point(lon, lat))):
            parkings.append({"nombre": feat["properties"]["nombre"], "lon": lon, "lat": lat})
    if not parkings:
        raise SystemExit("No hay ningún aparcamiento dentro de la zona efectiva")
    print(f"{len(parkings)} aparcamientos disponibles como parada")
    return parkings


# ---------------- OSRM ----------------
def pedir_tramo(origen, destino):
    """Ruta de origen a destino (lon, lat). Devuelve el JSON de OSRM o None."""
    coords = f"{origen[0]:.6f},{origen[1]:.6f};{destino[0]:.6f},{destino[1]:.6f}"
    params = {
        "overview": "full",
        "geometries": "geojson",
        "annotations": "nodes,duration,distance",
        "steps": "true",  # necesario para detectar cambios de sentido
    }
    r = requests.get(f"{OSRM_URL}/route/v1/driving/{coords}", params=params, timeout=10)
    r.raise_for_status()
    data = r.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        return None
    return data


def cambios_de_sentido(ruta):
    """Coordenadas (lon, lat) de cada cambio de sentido de la ruta."""
    return [
        step["maneuver"]["location"]
        for leg in ruta["legs"]
        for step in leg["steps"]
        if step["maneuver"].get("modifier") == "uturn"
    ]


def usa_via_restringida(ruta):
    """True si algún tramo pasa por una vía de acceso restringido (access=private, etc.).

    OSRM solo permite esas vías al principio o al final de un tramo (por si el origen o el
    destino están en ellas) y las marca con la clase «restricted».
    """
    return any(
        "restricted" in inter.get("classes", [])
        for leg in ruta["legs"]
        for step in leg["steps"]
        for inter in step["intersections"]
    )


def resumir_tramo(data):
    ruta = data["routes"][0]
    nodos = []
    for n in ruta["legs"][0]["annotation"]["nodes"]:
        if not nodos or nodos[-1] != n:
            nodos.append(n)
    return {
        "geometria": ruta["geometry"]["coordinates"],
        "duraciones_s": ruta["legs"][0]["annotation"]["duration"],
        "distancia_m": ruta["distance"],
        "duracion_s": ruta["duration"],
        "nodos_osm": nodos,
        "inicio": data["waypoints"][0]["location"],
        "fin": data["waypoints"][1]["location"],
    }


# ---------------- Generación ----------------
def generar(poligono, efectiva, parkings):
    m30 = cargar_m30()
    anillo = (poligono.buffer(DIST_MAX_ZBE)
              .difference(poligono.buffer(DIST_MIN_ZBE))
              .intersection(m30))

    rutas, intentos = [], 0
    descartes = {"sin_ruta": 0, "origen_destino": 0, "parking_lejos": 0,
                 "acceso_restringido": 0, "cambio_sentido": []}
    while len(rutas) < N_RUTAS and intentos < N_RUTAS * 30:
        intentos += 1
        a, b = punto_aleatorio(anillo), punto_aleatorio(anillo)
        if a.distance(b) < DIST_MIN_AB:
            continue
        parking = random.choice(parkings)
        estancia = random.randint(*ESTANCIA_MIN)
        p = (parking["lon"], parking["lat"])

        ida = pedir_tramo(a_lonlat(a), p)
        vuelta = pedir_tramo(p, a_lonlat(b)) if ida else None
        if ida is None or vuelta is None:
            descartes["sin_ruta"] += 1
            continue

        # OSRM ajusta A y B a la calle más cercana: deben seguir fuera de la zona y dentro de la M-30
        a_real = a_metros(Point(ida["waypoints"][0]["location"]))
        b_real = a_metros(Point(vuelta["waypoints"][1]["location"]))
        if any(efectiva.contains(q) or not m30.contains(q) for q in (a_real, b_real)):
            descartes["origen_destino"] += 1
            continue

        # OSRM ajusta la parada a la calle más cercana: no puede alejarse del aparcamiento
        p_utm = a_metros(Point(p))
        llegada = a_metros(Point(ida["waypoints"][1]["location"]))
        salida = a_metros(Point(vuelta["waypoints"][0]["location"]))
        if (llegada.distance(p_utm) > MAX_AJUSTE_PARKING
                or salida.distance(p_utm) > MAX_AJUSTE_PARKING):
            descartes["parking_lejos"] += 1
            continue

        # Se descarta si usa una calle de acceso restringido (p. ej. al ajustar A, B o la parada)
        if usa_via_restringida(ida["routes"][0]) or usa_via_restringida(vuelta["routes"][0]):
            descartes["acceso_restringido"] += 1
            continue

        # Regla conservadora: se descarta cualquier ruta con cambio de sentido
        uturns = cambios_de_sentido(ida["routes"][0]) + cambios_de_sentido(vuelta["routes"][0])
        if uturns:
            descartes["cambio_sentido"].append(uturns)
            continue

        t_ida, t_vuelta = resumir_tramo(ida), resumir_tramo(vuelta)
        coords = t_ida["geometria"] + t_vuelta["geometria"]
        linea_utm = a_metros(LineString(coords))

        rutas.append({
            "type": "Feature",
            "geometry": mapping(LineString(coords)),
            "properties": {
                "id": len(rutas) + 1,
                "distancia_m": round(t_ida["distancia_m"] + t_vuelta["distancia_m"]),
                "duracion_conduccion_s": round(t_ida["duracion_s"] + t_vuelta["duracion_s"]),
                "metros_dentro_zbe": round(linea_utm.intersection(efectiva).length),
                "origen": t_ida["inicio"],
                "destino": t_vuelta["fin"],
                "parking": {"nombre": parking["nombre"], "lon": p[0], "lat": p[1],
                            "estancia_min": estancia},
                "tramos": {"ida": t_ida, "vuelta": t_vuelta},
                # nodos por tramo: la unión en el aparcamiento no es un giro
                "nodos_osm": [t_ida["nodos_osm"], t_vuelta["nodos_osm"]],
            },
        })
        pr = rutas[-1]["properties"]
        print(f"Ruta {pr['id']}: {pr['distancia_m']} m, {pr['duracion_conduccion_s']} s conduciendo, "
              f"{pr['metros_dentro_zbe']} m dentro de la ZBE, "
              f"parada en «{parking['nombre']}» {estancia} min")

    print(f"\n{len(rutas)} rutas generadas en {intentos} intentos")
    print(f"Descartadas: {descartes['sin_ruta']} sin ruta, "
          f"{descartes['origen_destino']} con A o B fuera del área válida, "
          f"{descartes['parking_lejos']} con el aparcamiento lejos de la calle, "
          f"{descartes['acceso_restringido']} por calles de acceso restringido, "
          f"{len(descartes['cambio_sentido'])} por cambio de sentido")
    for uts in descartes["cambio_sentido"]:
        for lon, lat in uts:
            print(f"   cambio de sentido en lat={lat:.6f}, lon={lon:.6f}")
    return rutas


# ---------------- Mapa ----------------
def icono_parking(color):
    return folium.DivIcon(
        icon_size=(24, 24), icon_anchor=(12, 12),
        html=(f'<div style="background:{color};color:white;border:2px solid white;'
              'border-radius:50%;width:24px;height:24px;line-height:20px;text-align:center;'
              'font-weight:bold;font-family:Arial;box-shadow:0 0 3px #000">P</div>'))


def dibujar(rutas, parkings):
    # Fondo OSM (muestra los sentidos únicos): abrir con  python -m http.server 8000
    mapa = folium.Map(location=[40.4168, -3.7038], zoom_start=14, tiles=None)
    folium.TileLayer("OpenStreetMap", name="OpenStreetMap (sentidos)").add_to(mapa)
    # Fondo alternativo que funciona aunque se abra el HTML con doble clic
    folium.TileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
        attr="Tiles &copy; Esri", name="Esri (sin servidor)",
    ).add_to(mapa)

    folium.GeoJson(
        str(PERIMETRO), name="Perímetro ZBEDEP",
        style_function=lambda _: {"color": "red", "weight": 3, "fillOpacity": 0.05},
    ).add_to(mapa)
    if CALLES_LIBRES.exists():
        folium.GeoJson(
            str(CALLES_LIBRES), name="Calles de libre circulación",
            style_function=lambda _: {"color": "green", "weight": 6, "opacity": 0.6},
        ).add_to(mapa)

    capa_p = folium.FeatureGroup(name="Aparcamientos disponibles", show=False)
    for pk in parkings:
        folium.CircleMarker([pk["lat"], pk["lon"]], radius=4, color="#1f4e9c",
                            fill=True, tooltip=pk["nombre"]).add_to(capa_p)
    capa_p.add_to(mapa)

    for ruta in rutas:
        p = ruta["properties"]
        color = COLORES[(p["id"] - 1) % len(COLORES)]
        capa = folium.FeatureGroup(name=f"Ruta {p['id']}")

        for nombre, guion in (("ida", None), ("vuelta", "8 6")):
            latlon = [(lat, lon) for lon, lat in p["tramos"][nombre]["geometria"]]
            linea = folium.PolyLine(
                latlon, color=color, weight=4, opacity=0.8, dash_array=guion,
                tooltip=f"Ruta {p['id']} · {nombre}",
            ).add_to(capa)
            PolyLineTextPath(linea, "   ➤   ", repeat=True, offset=6,
                             attributes={"fill": color, "font-size": "16"}).add_to(capa)

        folium.Marker(p["origen"][::-1], tooltip=f"Ruta {p['id']}: A (origen)",
                      icon=folium.Icon(color="green", icon="play")).add_to(capa)
        folium.Marker([p["parking"]["lat"], p["parking"]["lon"]], icon=icono_parking(color),
                      tooltip=(f"Ruta {p['id']}: aparca en {p['parking']['nombre']} "
                               f"({p['parking']['estancia_min']} min)")).add_to(capa)
        folium.Marker(p["destino"][::-1], tooltip=f"Ruta {p['id']}: B (destino)",
                      icon=folium.Icon(color="red", icon="stop")).add_to(capa)
        capa.add_to(mapa)

    folium.LayerControl(collapsed=False).add_to(mapa)
    mapa.save(SALIDA / "mapa_rutas.html")


def main():
    random.seed(SEMILLA)
    SALIDA.mkdir(exist_ok=True)
    poligono, efectiva, _ = cargar_zona()
    parkings = cargar_parkings(efectiva)
    rutas = generar(poligono, efectiva, parkings)
    with open(SALIDA / "rutas.geojson", "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": rutas}, f, ensure_ascii=False)
    dibujar(rutas, parkings)
    print(f"Guardado {SALIDA / 'rutas.geojson'} y {SALIDA / 'mapa_rutas.html'}")


if __name__ == "__main__":
    main()