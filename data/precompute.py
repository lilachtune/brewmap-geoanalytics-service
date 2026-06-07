"""
Предварительный расчёт OSM-признаков для всех гексагонов Владивостока.

Первый запуск (чистая БД):
    python data/precompute.py

Принудительный перезапуск (перезаписать все данные реальными):
    python data/precompute.py --force

Флаг --force нужен если в БД оказались синтетические/тестовые данные.
Вода определяется автоматически — маркируются красным на карте.

OSM-данные загружаются одним запросом на всю область, затем считаются локально.
Водные зоны определяются по OSM-полигонам и отсутствию признаков застройки.
"""
import sys
import os
import logging
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tqdm import tqdm
from data.hexagon_grid import get_hexagons_for_bbox, h3_to_centroid
from data.osm_features import (
    fetch_area_osm,
    get_features_for_h3,
    get_features_from_area,
    is_point_water,
)
from data.water_zones import ensure_osm_water_cache, rebuild_water_h3_cache, is_island
from database.db import init_db, upsert_feature, get_all_features, delete_feature

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)
logger = logging.getLogger(__name__)

CENTER_LAT  = 43.115
CENTER_LNG  = 131.885
RADIUS_KM   = 12
RESOLUTION  = 8
OSM_RADIUS_KM = RADIUS_KM + 1   # запас для радиуса 300 м у крайних гексагонов

WATER_FEATURES = {
    "coffee_shops_count":    0,
    "residential_buildings": 0,
    "bus_stops_count":       0,
    "atm_count":             0,
    "university_distance":   9999,
    "office_buildings":      0,
}


def _is_water_placeholder(row):
    """Запись содержит только нулевые признаки водной зоны."""
    if not row:
        return False
    return (
        row.get("coffee_shops_count", 0) == 0
        and row.get("residential_buildings", 0) == 0
        and row.get("bus_stops_count", 0) == 0
        and row.get("atm_count", 0) == 0
        and (row.get("university_distance") or 9999) >= 9999
        and row.get("office_buildings", 0) == 0
    )


def _sync_water_flags(hexagons, area_data, universities):
    """Синхронизирует is_water по OSM-полигонам и признакам застройки."""
    existing = {r["h3_index"]: r for r in get_all_features()}

    def feats_at(lat, lng):
        return get_features_from_area(area_data, lat, lng, universities)

    water_set = set(rebuild_water_h3_cache(hexagons, area_data, feats_at))
    logger.info("Водных гексагонов по маске: %d", len(water_set))

    marked = unmarked = recompute = 0
    for h3_index in hexagons:
        lat, lng = h3_to_centroid(h3_index)
        row = existing.get(h3_index)

        if h3_index in water_set:
            if not row or not row.get("is_water") or not _is_water_placeholder(row):
                upsert_feature(h3_index, lat, lng, WATER_FEATURES, score=None, is_water=1)
                if not row or not row.get("is_water"):
                    marked += 1
        elif row and row.get("is_water"):
            if _is_water_placeholder(row):
                delete_feature(h3_index)
                recompute += 1
            else:
                upsert_feature(
                    h3_index, lat, lng,
                    {
                        "coffee_shops_count":    row.get("coffee_shops_count", 0),
                        "residential_buildings": row.get("residential_buildings", 0),
                        "bus_stops_count":       row.get("bus_stops_count", 0),
                        "atm_count":             row.get("atm_count", 0),
                        "university_distance":   row.get("university_distance", 9999),
                        "office_buildings":      row.get("office_buildings", 0),
                    },
                    score=row.get("score"),
                    is_water=0,
                )
            unmarked += 1

    if marked or unmarked:
        logger.info(
            "Синхронизация воды: +%d водных, −%d ложных (%d на пересчёт OSM)",
            marked, unmarked, recompute,
        )


def main():
    parser = argparse.ArgumentParser(description="Расчёт OSM-признаков для гексагонов")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Перезаписать все данные (нужно если в БД синтетические/тестовые данные)"
    )
    args = parser.parse_args()

    init_db()

    existing  = {r["h3_index"] for r in get_all_features()}
    hexagons  = get_hexagons_for_bbox(CENTER_LAT, CENTER_LNG, RADIUS_KM, RESOLUTION)

    # Обрезка гексагонов по заданному прямоугольнику (lat, lng)
    RECT_POLY = [
        (43.172682, 131.909930),  # верхний левый
        (43.080133, 131.841518),  # нижний левый
        (43.076385, 131.957086),  # правый нижний
        (43.150227, 132.049442),  # правый верхний
    ]

    def _point_in_poly(lat, lng, poly):
        # Ray casting algorithm for point-in-polygon
        x = lng; y = lat
        inside = False
        n = len(poly)
        for i in range(n):
            lat_i, lng_i = poly[i]
            lat_j, lng_j = poly[(i + 1) % n]
            if ((lat_i > y) != (lat_j > y)):
                xinters = (lng_j - lng_i) * (y - lat_i) / (lat_j - lat_i) + lng_i
                if x < xinters:
                    inside = not inside
        return inside

    filtered = []
    for h in hexagons:
        lat, lng = h3_to_centroid(h)
        if _point_in_poly(lat, lng, RECT_POLY):
            filtered.append(h)
    hexagons = filtered

    logger.info("Всего гексагонов в сетке (после обрезки по прямоугольнику): %d", len(hexagons))
    logger.info("Уже в БД: %d", len(existing))

    try:
        ensure_osm_water_cache()
        area_data = fetch_area_osm(CENTER_LAT, CENTER_LNG, radius_km=OSM_RADIUS_KM)
    except Exception as e:
        logger.error(
            "Не удалось загрузить OSM: %s\n"
            "Попробуй включить VPN и запустить снова.", e
        )
        sys.exit(1)

    universities = area_data.universities or [
        (43.1322, 131.9103),
        (43.1154, 131.8836),
        (43.1087, 131.8759),
    ]

    _sync_water_flags(hexagons, area_data, universities)
    existing = {r["h3_index"] for r in get_all_features()}

    def _is_land_hex(h):
        lat, lng = h3_to_centroid(h)
        if is_point_water(lat, lng, h3_index=h):
            return False
        # исключаем острова (гексагоны, окружённые водой)
        try:
            return not is_island(h, hexagons)
        except Exception:
            return True

    if args.force:
        to_process = [h for h in hexagons if _is_land_hex(h)]
        logger.info("Режим --force: перезаписываю %d сухопутных гексагонов", len(to_process))
    else:
        to_process = [h for h in hexagons if h not in existing and _is_land_hex(h)]
        logger.info("Нужно обработать: %d", len(to_process))

    if not to_process:
        logger.info("Все гексагоны уже обработаны. Для перезаписи используй --force")
        return

    logger.info("Вузов для расчёта: %d", len(universities))

    errors = 0
    for h3_index in tqdm(to_process, desc="Сбор данных"):
        lat, lng = h3_to_centroid(h3_index)
        try:
            features = get_features_for_h3(
                h3_index, lat, lng, universities, area_data=area_data
            )
            upsert_feature(h3_index, lat, lng, features, score=None, is_water=0)
        except Exception as e:
            logger.error("Ошибка для %s: %s", h3_index, e)
            errors += 1

    logger.info(
        "Готово! Обработано: %d. Ошибок: %d.",
        len(to_process), errors,
    )


if __name__ == "__main__":
    main()
