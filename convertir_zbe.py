"""Convierte los shapefiles de la ZBEDEP Distrito Centro a GeoJSON (WGS84)
y genera un mapa HTML para comprobarlos visualmente.

Estructura esperada:
    datos/zbedep_perimetro/          <- contenido del ZIP "ZBEDEP Distrito Centro"
    datos/zbedep_libre_circulacion/  <- contenido del ZIP "Calles de libre circulación"
"""
from pathlib import Path

import folium
import geopandas as gpd

DATOS = Path("datos")
CAPAS = {
    "perimetro": DATOS / "zbedep_perimetro",
    "libre_circulacion": DATOS / "zbedep_libre_circulacion",
}


def cargar_shapefile(carpeta: Path) -> gpd.GeoDataFrame:
    shp = next(carpeta.glob("*.shp"), None)
    if shp is None:
        raise FileNotFoundError(f"No hay ningún .shp en {carpeta}")
    gdf = gpd.read_file(shp)
    print(f"{shp.name}: {len(gdf)} elementos, CRS original = {gdf.crs}")
    # OSRM, Leaflet y el GPS trabajan en latitud/longitud (WGS84)
    return gdf.to_crs(epsg=4326)


def main() -> None:
    capas = {}
    for nombre, carpeta in CAPAS.items():
        if not carpeta.exists():
            print(f"Aviso: no existe {carpeta}, se omite")
            continue
        gdf = cargar_shapefile(carpeta)
        salida = DATOS / f"zbedep_{nombre}.geojson"
        gdf.to_file(salida, driver="GeoJSON")
        print(f"  -> guardado {salida}")
        capas[nombre] = gdf

    # Mapa de comprobación
    # Fondo por defecto: CartoDB (funciona aunque abras el HTML con doble clic).
    # Capa alternativa: OpenStreetMap estándar (muestra flechas de sentido único,
    # pero solo carga si abres el mapa a través de un servidor local, no como archivo).
    mapa = folium.Map(location=[40.4168, -3.7038], zoom_start=14, tiles="CartoDB positron")
    folium.TileLayer("OpenStreetMap", name="OpenStreetMap (sentidos)").add_to(mapa)
    if "perimetro" in capas:
        folium.GeoJson(
            capas["perimetro"],
            name="Perímetro ZBEDEP",
            style_function=lambda _: {"color": "red", "weight": 3, "fillOpacity": 0.1},
        ).add_to(mapa)
    if "libre_circulacion" in capas:
        folium.GeoJson(
            capas["libre_circulacion"],
            name="Calles de libre circulación",
            style_function=lambda _: {"color": "green", "weight": 5},
        ).add_to(mapa)
    folium.LayerControl().add_to(mapa)
    mapa.save("mapa_zbedep.html")
    print("Mapa guardado en mapa_zbedep.html (ábrelo en el navegador)")


if __name__ == "__main__":
    main()