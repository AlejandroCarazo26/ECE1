"""Definición de la zona de la ZBEDEP Distrito Centro usada por todos los scripts.

Hay dos geometrías:
    - poligono:  el perímetro oficial tal cual viene en los datos abiertos.
    - efectiva:  la zona donde circular SÍ cuenta como estar dentro. Se obtiene quitando
                 al polígono las calles del propio perímetro y las calles de libre
                 circulación (p. ej. Gran Vía de San Francisco), que se pueden recorrer
                 sin entrar en la ZBEDEP aunque el polígono las abarque.

Todas las geometrías se devuelven en metros (ETRS89 / UTM 30N, EPSG:25830).
"""
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from pyproj import Transformer
from shapely.ops import polygonize, unary_union

PERIMETRO = Path("datos/zbedep_perimetro.geojson")
CALLES_LIBRES = Path("datos/zbedep_libre_circulacion.geojson")
CRS_METROS = 25830

# Hipótesis de trabajo (documentar en la memoria y ajustar si hace falta):
MARGEN_PERIMETRO_M = 12   # medio ancho de las calles que forman el perímetro (Rondas, etc.)
ANCHO_CALLE_LIBRE_M = 20  # distancia al eje de una calle libre que sigue contando como esa calle


_A_METROS = Transformer.from_crs(4326, CRS_METROS, always_xy=True)
_A_GRADOS = Transformer.from_crs(CRS_METROS, 4326, always_xy=True)


def _reproyectar(geom, transformador):
    return shapely.transform(
        geom, lambda c: np.column_stack(transformador.transform(c[:, 0], c[:, 1])))


def a_metros(geom):
    """Geometría en lon/lat (WGS84) -> metros (EPSG:25830)."""
    return _reproyectar(geom, _A_METROS)


def a_grados(geom):
    """Geometría en metros (EPSG:25830) -> lon/lat (WGS84)."""
    return _reproyectar(geom, _A_GRADOS)


def _leer(ruta: Path):
    return unary_union(gpd.read_file(ruta).to_crs(epsg=CRS_METROS).geometry)


def cargar_poligono():
    geom = _leer(PERIMETRO)
    if geom.geom_type in ("LineString", "MultiLineString"):
        poligonos = list(polygonize(geom))
        if not poligonos:
            raise ValueError("El perímetro no forma un polígono cerrado")
        geom = unary_union(poligonos)
    return geom


def cargar_calles_libres():
    if not CALLES_LIBRES.exists():
        print(f"Aviso: no existe {CALLES_LIBRES}; no se descuentan calles de libre circulación")
        return None
    return _leer(CALLES_LIBRES)


def cargar_zona():
    """Devuelve (poligono, efectiva, calles_libres) en metros."""
    poligono = cargar_poligono()
    efectiva = poligono.buffer(-MARGEN_PERIMETRO_M)
    libres = cargar_calles_libres()
    if libres is not None:
        efectiva = efectiva.difference(libres.buffer(ANCHO_CALLE_LIBRE_M))
    return poligono, efectiva, libres