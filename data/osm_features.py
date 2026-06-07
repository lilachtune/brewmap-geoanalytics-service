import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import List, Tuple

import overpy
import logging
from math import sqrt, sin, cos, atan2, radians

logger = logging.getLogger(__name__)

# overpass-api.de отклоняет запросы без описательного User-Agent (HTTP 406)
_USER_AGENT = "CoffeeAdvisor/1.0 (Vladivostok geodata precompute; educational project)"
_OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
_DEFAULT_TIMEOUT_S = 90
_BULK_TIMEOUT_S = 300
_MAX_RETRIES = 5
_RETRY_BASE_DELAY_S = 8.0

Point = Tuple[float, float]


@dataclass
class AreaOSMData:
    """Все OSM-объекты области, загруженные одним запросом."""
    cafes:        List[Point] = field(default_factory=list)
    residentials: List[Point] = field(default_factory=list)
    bus_stops:    List[Point] = field(default_factory=list)
    atms:         List[Point] = field(default_factory=list)
    offices:      List[Point] = field(default_factory=list)
    universities: List[Point] = field(default_factory=list)


class OverpassWithUserAgent(overpy.Overpass):
    """Overpass-клиент с User-Agent, retry при 429/504/таймаутах и резервным mirror."""

    def __init__(self, urls=None, **kwargs):
        urls = urls or _OVERPASS_URLS
        super().__init__(url=urls[0], **kwargs)
        self.urls = list(urls)

    def _request_once(self, url, query, timeout_s):
        req = urllib.request.Request(
            url,
            data=query,
            headers={
                "User-Agent": _USER_AGENT,
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                return self.parse_json(resp.read())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                raise overpy.exception.OverpassTooManyRequests()
            if e.code == 504:
                raise overpy.exception.OverpassGatewayTimeout()
            raise overpy.exception.OverpassUnknownHTTPStatusCode(e.code)

    def query(self, query, timeout_s=_DEFAULT_TIMEOUT_S):
        if not isinstance(query, bytes):
            query = query.encode("utf-8")

        last_exc = None
        for url_idx, url in enumerate(self.urls):
            if url_idx > 0:
                logger.warning("Переключаюсь на резервный mirror: %s", url)

            for attempt in range(_MAX_RETRIES):
                try:
                    return self._request_once(url, query, timeout_s)
                except (
                    overpy.exception.OverpassTooManyRequests,
                    overpy.exception.OverpassGatewayTimeout,
                ) as e:
                    last_exc = e
                    if attempt + 1 >= _MAX_RETRIES:
                        break
                    delay = _RETRY_BASE_DELAY_S * (2 ** attempt)
                    code = 429 if isinstance(e, overpy.exception.OverpassTooManyRequests) else 504
                    logger.warning(
                        "Overpass %s (%s), попытка %d/%d, повтор через %.0f с",
                        code, url, attempt + 1, _MAX_RETRIES, delay,
                    )
                    time.sleep(delay)
                except (urllib.error.URLError, TimeoutError, OSError) as e:
                    last_exc = e
                    reason = getattr(e, "reason", e)
                    if attempt + 1 >= _MAX_RETRIES:
                        break
                    delay = _RETRY_BASE_DELAY_S * (attempt + 1)
                    logger.warning(
                        "Сеть (%s): %s, попытка %d/%d, повтор через %.0f с",
                        url, reason, attempt + 1, _MAX_RETRIES, delay,
                    )
                    time.sleep(delay)

        if last_exc:
            raise last_exc
        raise RuntimeError("Overpass: все серверы недоступны")


api = OverpassWithUserAgent()

# Кеш признаков в памяти: h3_index → dict
_cache: dict = {}
_area_cache: AreaOSMData | None = None


def _haversine_m(lat1, lon1, lat2, lon2):
    """Расстояние в метрах между двумя точками (формула гаверсинусов)."""
    R    = 6_371_000
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a    = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * R * atan2(sqrt(a), sqrt(1 - a))


def _bbox_from_center(lat, lng, radius_m):
    """Возвращает (юг, запад, север, восток) bounding box вокруг точки."""
    delta_lat = radius_m / 111_320
    delta_lng = radius_m / (111_320 * cos(radians(lat)))
    return (lat - delta_lat, lng - delta_lng, lat + delta_lat, lng + delta_lng)


def _way_center(way, result):
    """Центроид way: из out center или среднее по узлам."""
    if way.center_lat and way.center_lon:
        return float(way.center_lat), float(way.center_lon)
    lats, lngs = [], []
    for nid in way.nodes:
        node = result.get_node(nid)
        if node.lat and node.lon:
            lats.append(float(node.lat))
            lngs.append(float(node.lon))
    if lats:
        return sum(lats) / len(lats), sum(lngs) / len(lngs)
    return None


def _count_in_radius(points: List[Point], lat, lng, radius_m) -> int:
    r2 = radius_m  # compare by distance, not squared (haversine)
    return sum(1 for plat, plng in points if _haversine_m(lat, lng, plat, plng) <= r2)


def is_point_water(lat, lng, area_features=None, h3_index=None):
    from data.water_zones import is_point_water as _check
    return _check(lat, lng, area_features=area_features, h3_index=h3_index)


def fetch_area_osm(center_lat=43.115, center_lng=131.885, radius_km=13):
    """
    Загружает все нужные OSM-объекты для области одним запросом.
    radius_km чуть больше сетки, чтобы покрыть радиус 300 м у крайних гексагонов.
    """
    global _area_cache
    if _area_cache is not None:
        return _area_cache

    bbox = _bbox_from_center(center_lat, center_lng, radius_km * 1000)
    s, w, n, e = bbox
    query = f"""
    [out:json][timeout:180];
    (
      node["amenity"="cafe"]({s},{w},{n},{e});
      node["shop"="coffee"]({s},{w},{n},{e});
      way["building"="residential"]({s},{w},{n},{e});
      way["building"="apartments"]({s},{w},{n},{e});
      way["building"="house"]({s},{w},{n},{e});
      way["building"="detached"]({s},{w},{n},{e});
      way["building"="semidetached_house"]({s},{w},{n},{e});
      way["building"="terrace"]({s},{w},{n},{e});
      way["building"="multi_family"]({s},{w},{n},{e});
      way["building"="yes"]({s},{w},{n},{e});
      node["highway"="bus_stop"]({s},{w},{n},{e});
      node["public_transport"="platform"]({s},{w},{n},{e});
      node["public_transport"="stop_position"]({s},{w},{n},{e});
      node["amenity"="bus_station"]({s},{w},{n},{e});
      node["railway"="tram_stop"]({s},{w},{n},{e});
      node["amenity"="atm"]({s},{w},{n},{e});
      way["building"="office"]({s},{w},{n},{e});
      way["building"="commercial"]({s},{w},{n},{e});
      way["building"="retail"]({s},{w},{n},{e});
      node["office"]({s},{w},{n},{e});
      node["workplace"]({s},{w},{n},{e});
      node["amenity"="university"]({s},{w},{n},{e});
      way["amenity"="university"]({s},{w},{n},{e});
    );
    out center;
    """
    logger.info(
        "Загружаю OSM для всей области одним запросом (таймаут %d с)...",
        _BULK_TIMEOUT_S,
    )
    result = api.query(query, timeout_s=_BULK_TIMEOUT_S)
    data = AreaOSMData()

    for node in result.nodes:
        if not node.lat or not node.lon:
            continue
        lat, lng = float(node.lat), float(node.lon)
        tags = node.tags
        # cafes / coffee shops
        if tags.get("amenity") == "cafe" or tags.get("shop") == "coffee":
            data.cafes.append((lat, lng))
        # bus stops and related public transport nodes
        elif tags.get("highway") == "bus_stop" \
                or tags.get("public_transport") in ("platform", "stop_position", "stop_area") \
                or tags.get("amenity") == "bus_station" \
                or tags.get("railway") == "tram_stop":
            data.bus_stops.append((lat, lng))
        # ATMs
        elif tags.get("amenity") == "atm":
            data.atms.append((lat, lng))
        # universities
        elif tags.get("amenity") == "university":
            data.universities.append((lat, lng))
        # offices / workplaces
        elif tags.get("office") or tags.get("workplace"):
            data.offices.append((lat, lng))

    for way in result.ways:
        center = _way_center(way, result)
        if not center:
            continue
        lat, lng = center
        tags = way.tags
        # broaden residential building types
        if tags.get("building") in ("residential", "apartments", "house", "detached", "semidetached_house", "terrace", "multi_family", "yes"):
            data.residentials.append((lat, lng))
        elif tags.get("building") in ("office", "commercial", "retail") or tags.get("office") or tags.get("workplace"):
            data.offices.append((lat, lng))
        elif tags.get("amenity") == "university":
            data.universities.append((lat, lng))

    logger.info(
        "OSM загружен: кофеен=%d, жилых=%d, остановок=%d, ATM=%d, офисов=%d, вузов=%d",
        len(data.cafes), len(data.residentials), len(data.bus_stops),
        len(data.atms), len(data.offices), len(data.universities),
    )
    _area_cache = data
    return data


def get_features_from_area(area: AreaOSMData, lat, lng, university_locations=None):
    """Считает признаки гексагона по предзагруженным OSM-данным (без сети)."""
    univ_locs = university_locations or area.universities
    univ_dist = 9999.0
    for ulat, ulng in univ_locs:
        d = _haversine_m(lat, lng, ulat, ulng)
        if d < univ_dist:
            univ_dist = d

    return {
        "coffee_shops_count":    _count_in_radius(area.cafes, lat, lng, 300),
        # увеличить радиус поиска зданий и инфраструктуры — частые пограничные случаи
        "residential_buildings": _count_in_radius(area.residentials, lat, lng, 300),
        "bus_stops_count":       _count_in_radius(area.bus_stops, lat, lng, 300),
        "atm_count":             _count_in_radius(area.atms, lat, lng, 300),
        "university_distance":   univ_dist,
        "office_buildings":      _count_in_radius(area.offices, lat, lng, 300),
    }


def get_features_for_h3(h3_index, lat, lng, university_locations=None, area_data=None):
    """
    Возвращает словарь OSM-признаков для центроида гексагона.
    Если передан area_data — считает локально без запросов к API.
    """
    if h3_index in _cache:
        return _cache[h3_index]

    if area_data is not None:
        result = get_features_from_area(area_data, lat, lng, university_locations)
        _cache[h3_index] = result
        return result

    try:
        result = _fetch_osm(lat, lng, university_locations)
        _cache[h3_index] = result
        return result
    except Exception as e:
        logger.error(f"Ошибка OSM для {h3_index}: {e}")
        fallback = {
            "coffee_shops_count":    0,
            "residential_buildings": 0,
            "bus_stops_count":       0,
            "atm_count":             0,
            "university_distance":   9999,
            "office_buildings":      0,
        }
        _cache[h3_index] = fallback
        return fallback


def _fetch_osm(lat, lng, university_locations=None):
    """Одиночный Overpass-запрос для гексагона (legacy)."""
    r300 = _bbox_from_center(lat, lng, 300)
    r200 = _bbox_from_center(lat, lng, 300)

    query = f"""
    [out:json][timeout:25];
    (
      node["amenity"="cafe"]({r300[0]},{r300[1]},{r300[2]},{r300[3]});
      node["shop"="coffee"]({r300[0]},{r300[1]},{r300[2]},{r300[3]});
      way["building"="residential"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      way["building"="apartments"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      way["building"="house"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      node["highway"="bus_stop"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      node["public_transport"="platform"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      node["public_transport"="stop_position"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      node["amenity"="bus_station"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      node["railway"="tram_stop"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      node["amenity"="atm"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      way["building"="office"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      way["building"="commercial"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      node["office"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
      node["workplace"]({r200[0]},{r200[1]},{r200[2]},{r200[3]});
    );
    out center;
    """

    result = api.query(query)
    area = AreaOSMData()
    for node in result.nodes:
        if not node.lat or not node.lon:
            continue
        nlat, nlng = float(node.lat), float(node.lon)
        tags = node.tags
        # cafes
        if tags.get("amenity") == "cafe" or tags.get("shop") == "coffee":
            area.cafes.append((nlat, nlng))
        # bus stops / public transport
        elif tags.get("highway") == "bus_stop" \
                or tags.get("public_transport") in ("platform", "stop_position", "stop_area") \
                or tags.get("amenity") == "bus_station" \
                or tags.get("railway") == "tram_stop":
            area.bus_stops.append((nlat, nlng))
        # ATMs
        elif tags.get("amenity") == "atm":
            area.atms.append((nlat, nlng))
        # offices / workplaces
        elif tags.get("office") or tags.get("workplace"):
            area.offices.append((nlat, nlng))
    for way in result.ways:
        center = _way_center(way, result)
        if not center:
            continue
        wlat, wlng = center
        tags = way.tags
        if tags.get("building") in ("residential", "apartments", "house", "detached", "terrace"):
            area.residentials.append((wlat, wlng))
        elif tags.get("building") in ("office", "commercial") or tags.get("office") or tags.get("workplace"):
            area.offices.append((wlat, wlng))

    return get_features_from_area(area, lat, lng, university_locations)


def fetch_universities(center_lat=43.115, center_lng=131.885, radius_km=20):
    """Координаты вузов — из bulk-загрузки или fallback."""
    try:
        area = fetch_area_osm(center_lat, center_lng, radius_km=radius_km)
        if area.universities:
            logger.info("Найдено вузов: %d", len(area.universities))
            return list(area.universities)
    except Exception as e:
        logger.error("Ошибка загрузки вузов: %s", e)

    return [
        (43.1322, 131.9103),   # ДВФУ
        (43.1154, 131.8836),   # ВГУЭС
        (43.1087, 131.8759),   # ТГЭУ
    ]
