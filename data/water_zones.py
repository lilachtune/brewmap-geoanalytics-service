"""
Определение водных зон для гексагонов Владивостока.

1. Полигоны natural=water/bay из OSM (кеш data/cache/water_polygons.geojson)
2. Вода определяется только если: OSM-полигон ИЛИ отсутствие признаков застройки
3. После precompute — точный список H3 в data/cache/water_h3.json
"""
import json
import os
from math import cos, radians, sin, asin, sqrt

from shapely.geometry import Point, Polygon, shape
from shapely.prepared import prep
import h3

_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(_DIR, "cache")
WATER_GEOJSON = os.path.join(CACHE_DIR, "water_polygons.geojson")
WATER_H3_PATH = os.path.join(CACHE_DIR, "water_h3.json")

_CENTER_LAT = 43.115
_CENTER_LNG = 131.885
_RADIUS_KM = 12

# Водные зоны определяются только по OSM-полигонам
_osm_water = None
_water_h3 = None


def _haversine_km(lat1, lon1, lat2, lon2):
    r = 6371
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * r * asin(sqrt(a))


def _in_grid(lat, lng):
    return _haversine_km(_CENTER_LAT, _CENTER_LNG, lat, lng) <= _RADIUS_KM


def _load_osm_water():
    global _osm_water
    if _osm_water is not None:
        return _osm_water
    if not os.path.exists(WATER_GEOJSON):
        return None
    with open(WATER_GEOJSON, encoding="utf-8") as f:
        fc = json.load(f)
    geom = shape(fc["features"][0]["geometry"])
    _osm_water = prep(geom)
    return _osm_water


def _load_water_h3():
    global _water_h3
    if _water_h3 is not None:
        return _water_h3
    if os.path.exists(WATER_H3_PATH):
        with open(WATER_H3_PATH, encoding="utf-8") as f:
            _water_h3 = set(json.load(f))
    else:
        _water_h3 = set()
    return _water_h3


def _has_land_signals(features) -> bool:
    if not features:
        return False
    return (
        features.get("residential_buildings", 0) > 0
        or features.get("bus_stops_count", 0) > 0
        or features.get("office_buildings", 0) > 0
        or features.get("coffee_shops_count", 0) > 0
        or features.get("atm_count", 0) > 0
    )


def get_mainland_set(hexagons, water_h3=None):
    """
    Return set of hexagons considered mainland by finding the largest connected
    component among land hexagons (hexagons minus water_h3).
    """
    if water_h3 is None:
        water_h3 = _load_water_h3()
    hex_set = set(hexagons)
    if not water_h3:
        # if no water info, consider everything mainland
        return hex_set
    land = hex_set - set(water_h3)
    if not land:
        return set()
    # BFS to find connected components
    from collections import deque
    seen = set()
    components = []
    for start in land:
        if start in seen:
            continue
        q = deque([start])
        comp = set([start])
        seen.add(start)
        while q:
            node = q.popleft()
            # neighbors within grid
            neigh = set(h3.k_ring(node, 1)) & land
            for n in neigh:
                if n not in seen:
                    seen.add(n)
                    comp.add(n)
                    q.append(n)
        components.append(comp)
    # choose largest component as mainland
    mainland = max(components, key=len)
    return mainland


def is_island(h3_index, hexagons, water_h3=None):
    """
    Returns True if h3_index is not part of the main mainland component.
    """
    mainland = get_mainland_set(hexagons, water_h3=water_h3)
    return h3_index not in mainland


def is_point_water_local(lat, lng, area_features=None):
    """
    True — акватория (по OSM-полигонам). 
    area_features: результат get_features_from_area() для точки.
    Без area_features используется кеш water_h3.json (если есть).
    """
    if not _in_grid(lat, lng):
        return False

    if area_features is not None:
        if _has_land_signals(area_features):
            return False
        point = Point(lng, lat)
        osm = _load_osm_water()
        if osm and osm.intersects(point):
            return True
        return False

    # Быстрый путь: предрасчитанный набор H3
    return False


def is_h3_water(h3_index, lat, lng, area_features=None):
    """Проверка воды для гексагона (предпочтительный API)."""
    if area_features is not None:
        return is_point_water_local(lat, lng, area_features)
    h3_set = _load_water_h3()
    if h3_set:
        return h3_index in h3_set
    return is_point_water_local(lat, lng, area_features=None)


def is_point_water(lat, lng, area_features=None, h3_index=None):
    if h3_index and area_features is None:
        return is_h3_water(h3_index, lat, lng)
    return is_point_water_local(lat, lng, area_features)


def rebuild_water_h3_cache(hexagons, area_data, get_features_fn):
    """
    Пересчитывает water_h3.json по OSM-полигонам и признакам застройки.
    get_features_fn(lat, lng) -> dict признаков.
    """
    os.makedirs(CACHE_DIR, exist_ok=True)
    water = []
    for h3_index in hexagons:
        lat, lng = __import__(
            "data.hexagon_grid", fromlist=["h3_to_centroid"]
        ).h3_to_centroid(h3_index)
        feats = get_features_fn(lat, lng)
        if is_point_water_local(lat, lng, feats):
            water.append(h3_index)
    with open(WATER_H3_PATH, "w", encoding="utf-8") as f:
        json.dump(sorted(water), f, ensure_ascii=False)
    global _water_h3
    _water_h3 = set(water)
    return water


def ensure_osm_water_cache():
    """Скачивает OSM-полигоны воды, если кеша нет."""
    if os.path.exists(WATER_GEOJSON):
        return WATER_GEOJSON
    from data.build_water_cache import fetch_water_geojson
    return fetch_water_geojson()
