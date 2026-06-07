"""Скачивает полигоны воды из OSM (ways) и сохраняет локальный кеш."""
import json
import os
import sys
import urllib.request

from shapely.geometry import Polygon, mapping, shape
from shapely.ops import unary_union
from shapely.prepared import prep

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CACHE_DIR = os.path.join(os.path.dirname(__file__), "cache")
CACHE_PATH = os.path.join(CACHE_DIR, "water_polygons.geojson")
H3_CACHE_PATH = os.path.join(CACHE_DIR, "water_h3.json")

S, W, N, E = 43.00, 131.72, 43.24, 132.06
_USER_AGENT = "CoffeeAdvisor/1.0 (Vladivostok water cache)"
_OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
_TIMEOUT = 120


def _fetch_osm_json(query: str) -> dict:
    data = query.encode("utf-8")
    last_err = None
    for url in _OVERPASS_URLS:
        req = urllib.request.Request(
            url,
            data=data,
            headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                return json.loads(resp.read())
        except Exception as e:
            last_err = e
    raise last_err


def _element_to_polygon(el):
    geom = el.get("geometry")
    if not geom or len(geom) < 3:
        return None
    coords = [(pt["lon"], pt["lat"]) for pt in geom]
    if coords[0] != coords[-1]:
        coords.append(coords[0])
    poly = Polygon(coords)
    if not poly.is_valid:
        poly = poly.buffer(0)
    if poly.is_empty or poly.area < 1e-8:
        return None
    return poly


def fetch_water_geojson(force=False):
    if os.path.exists(CACHE_PATH) and not force:
        return CACHE_PATH

    query = f"""
    [out:json][timeout:90];
    (
      way["natural"="water"]({S},{W},{N},{E});
      way["natural"="bay"]({S},{W},{N},{E});
      way["natural"="strait"]({S},{W},{N},{E});
      way["landuse"="reservoir"]({S},{W},{N},{E});
    );
    out geom;
    """
    data = _fetch_osm_json(query)
    polys = []
    for el in data.get("elements", []):
        if el.get("type") != "way":
            continue
        poly = _element_to_polygon(el)
        if poly is not None:
            polys.append(poly)

    if not polys:
        raise RuntimeError("OSM не вернул полигоны воды")

    merged = unary_union(polys)
    os.makedirs(CACHE_DIR, exist_ok=True)
    fc = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "properties": {"polygons": len(polys), "source": "osm-ways"},
            "geometry": mapping(merged),
        }],
    }
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(fc, f, ensure_ascii=False)
    print(f"Saved {len(polys)} OSM water ways -> {CACHE_PATH}")
    return CACHE_PATH


def build_h3_water_set(hexagons):
    water_geom = load_water_geometry()
    water_h3 = []
    for h in hexagons:
        lat, lng = __import__("data.hexagon_grid", fromlist=["h3_to_centroid"]).h3_to_centroid(h)
        if water_geom.intersects(__import__("shapely.geometry", fromlist=["Point"]).Point(lng, lat)):
            water_h3.append(h)
    with open(H3_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(sorted(water_h3), f)
    print(f"Water H3 cells: {len(water_h3)} -> {H3_CACHE_PATH}")
    return water_h3


_water_prep = None


def load_water_geometry():
    global _water_prep
    if _water_prep is not None:
        return _water_prep
    if not os.path.exists(CACHE_PATH):
        fetch_water_geojson()
    with open(CACHE_PATH, encoding="utf-8") as f:
        fc = json.load(f)
    geom = shape(fc["features"][0]["geometry"])
    _water_prep = prep(geom)
    return _water_prep


if __name__ == "__main__":
    fetch_water_geojson(force=True)
    from data.hexagon_grid import get_hexagons_for_bbox
    hexagons = get_hexagons_for_bbox(43.115, 131.885, 12, 8)
    build_h3_water_set(hexagons)
