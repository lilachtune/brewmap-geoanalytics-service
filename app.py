"""
BrewMap — геоаналитический сервис оценки перспективности
открытия кофейни во Владивостоке.
"""
import os
import sys
import json
import logging
import subprocess
import threading

import joblib
import numpy as np
from flask import Flask, jsonify, render_template, request
from flask_cors import CORS

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database.db import (
    init_db, get_all_features, get_feature_by_h3,
    add_feedback, get_last_feedback_id,
)
from data.hexagon_grid import h3_to_geojson
from data.water_zones import is_island

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[
        logging.FileHandler(os.path.join(os.path.dirname(__file__), "logs", "app.log")),
        logging.StreamHandler(),
    ]
)
logger = logging.getLogger(__name__)

MODEL_PATH        = os.path.join(os.path.dirname(__file__), "model", "model.pkl")
FEATURE_COLS_PATH = os.path.join(os.path.dirname(__file__), "model", "feature_columns.json")
RETRAIN_THRESHOLD = 10

app = Flask(__name__)
CORS(app)

# ── Глобальное состояние ──────────────────────────────────────────────────────
model          = None
feature_columns = []
score_cache    = {}    # h3_index → float
heatmap_cache  = None  # кешированный GeoJSON-ответ для /api/heatmap
last_retrain_id = 0
_retrain_lock  = threading.Lock()


# ── Утилиты для score ─────────────────────────────────────────────────────────

def university_proximity(dist_m):
    """Преобразует расстояние до вуза в признак близости (0–1]."""
    return 1.0 / (1.0 + (dist_m or 9999) / 100.0)


def score_to_color(score):
    """Интерполяция цвета: красный (0) → жёлтый (50) → зелёный (100)."""
    s = max(0.0, min(100.0, float(score)))
    if s <= 50:
        t = s / 50.0
        r, g, b = 255, int(255 * t), 0
    else:
        t = (s - 50) / 50.0
        r, g, b = int(255 * (1 - t)), 255, 0
    return "#{:02x}{:02x}{:02x}".format(r, g, b)


def build_feature_vector(row):
    """Собирает вектор признаков из строки БД в зафиксированном порядке."""
    dist = row.get("university_distance", 9999) or 9999
    mapping = {
        "coffee_shops_count":    row.get("coffee_shops_count", 0) or 0,
        "residential_buildings": row.get("residential_buildings", 0) or 0,
        "bus_stops_count":       row.get("bus_stops_count", 0) or 0,
        "atm_count":             row.get("atm_count", 0) or 0,
        "university_proximity":  university_proximity(dist),
        "office_buildings":      row.get("office_buildings", 0) or 0,
    }
    return [mapping[col] for col in feature_columns]


def predict_score(row):
    """Возвращает предсказанный score. Водные зоны всегда получают 0."""
    if row.get("is_water"):
        return 0.0
    if model is None:
        return 50.0
    X = np.array([build_feature_vector(row)])
    return float(np.clip(model.predict(X)[0], 0, 100))


def get_color(row, score):
    """Цвет гексагона: водные зоны получают красный (как score=0)."""
    if row.get("is_water"):
        return score_to_color(0)   # #ff0000 — запретная зона
    return score_to_color(score)


# ── Загрузка модели ───────────────────────────────────────────────────────────

def load_model():
    global model, feature_columns
    if not os.path.exists(MODEL_PATH):
        logger.info("Модель не найдена, запускаю первичное обучение...")
        subprocess.run(
            [sys.executable, "model/train_initial.py"],
            cwd=os.path.dirname(__file__)
        )
    try:
        model = joblib.load(MODEL_PATH)
        with open(FEATURE_COLS_PATH) as f:
            feature_columns = json.load(f)
        logger.info(f"Модель загружена. Признаки: {feature_columns}")
    except Exception as e:
        logger.error(f"Ошибка загрузки модели: {e}")


def reload_model():
    """Перечитывает модель и пересчитывает все score после retrain."""
    load_model()
    recompute_scores()
    logger.info("Модель перезагружена, score обновлены.")


def recompute_scores():
    """Пересчитывает score для всех гексагонов и инвалидирует heatmap-кеш."""
    global score_cache, heatmap_cache
    rows = get_all_features()
    new_cache = {row["h3_index"]: predict_score(row) for row in rows}
    score_cache   = new_cache
    heatmap_cache = None   # следующий /api/heatmap пересоберёт GeoJSON
    logger.info(f"Score вычислены для {len(score_cache)} гексагонов.")


# ── Логика переобучения ───────────────────────────────────────────────────────

def maybe_retrain():
    """Запускает retrain.py если накопилось ≥10 новых фидбеков."""
    global last_retrain_id
    with _retrain_lock:
        current_id = get_last_feedback_id()
        new_count  = current_id - last_retrain_id
        if new_count >= RETRAIN_THRESHOLD:
            logger.info(f"Запускаю переобучение после {new_count} новых оценок...")
            last_retrain_id = current_id
            proc = subprocess.Popen(
                [sys.executable, "model/retrain.py"],
                cwd=os.path.dirname(__file__)
            )
            # Ждём завершения в фоновом потоке
            threading.Thread(target=_wait_retrain, args=(proc,), daemon=True).start()


def _wait_retrain(proc):
    proc.wait()
    if proc.returncode == 0:
        logger.info("Переобучение завершено. Перезагружаю модель...")
        reload_model()
    else:
        logger.error(f"Переобучение завершилось с ошибкой (код {proc.returncode})")


# ── Маршруты API ──────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/heatmap")
def heatmap():
    """GeoJSON со всеми гексагонами. Результат кешируется до следующего retrain."""
    global heatmap_cache
    if heatmap_cache is not None:
        return app.response_class(
            response=heatmap_cache,
            status=200,
            mimetype="application/json"
        )

    rows = get_all_features()
    fc = {"type": "FeatureCollection", "features": []}
    all_h3 = [r["h3_index"] for r in rows]
    for row in rows:
        h     = row["h3_index"]
        score = score_cache.get(h, predict_score(row))
        try:
            island_flag = is_island(h, all_h3)
        except Exception:
            island_flag = False
        # Additional heuristic: east of 131.98 considered island/peninsula — exclude
        try:
            if row.get('lng') is not None and float(row.get('lng')) > 131.98:
                island_flag = True
        except Exception:
            pass
        fc["features"].append({
            "type": "Feature",
            "geometry": h3_to_geojson(h),
            "properties": {
                "h3_index": h,
                "score":    round(score, 1),
                "color":    get_color(row, score),
                "is_water": bool(row.get("is_water", 0)),
                "is_island": bool(island_flag),
            }
        })

    heatmap_cache = json.dumps(fc, ensure_ascii=False)
    return app.response_class(
        response=heatmap_cache, status=200, mimetype="application/json"
    )


@app.route("/api/features/<h3_index>")
def get_features(h3_index):
    """Детали по одному гексагону: score, цвет, факторы, флаг водной зоны."""
    row = get_feature_by_h3(h3_index)
    if not row:
        return jsonify({"error": "Гексагон не найден"}), 404

    score    = score_cache.get(h3_index, predict_score(row))
    dist     = row.get("university_distance", 9999) or 9999
    is_water = bool(row.get("is_water", 0))

    return jsonify({
        "h3_index": h3_index,
        "score":    round(score, 1),
        "color":    get_color(row, score),
        "is_water": is_water,
        "factors": {
            "coffee_shops_count":    row.get("coffee_shops_count", 0) or 0,
            "residential_buildings": row.get("residential_buildings", 0) or 0,
            "bus_stops_count":       row.get("bus_stops_count", 0) or 0,
            "atm_count":             row.get("atm_count", 0) or 0,
            "university_distance":   round(dist),
            "office_buildings":      row.get("office_buildings", 0) or 0,
        }
    })





@app.route("/api/feedback", methods=["POST"])
def feedback():
    """Сохраняет оценку краудсорсера и при необходимости запускает переобучение."""
    data = request.get_json()
    if not data:
        return jsonify({"error": "Тело запроса отсутствует"}), 400

    h3_index = data.get("h3_index")
    label    = data.get("label")

    if not h3_index or label not in (0, 1):
        return jsonify({"error": "Некорректные данные"}), 400

    row = get_feature_by_h3(h3_index)
    if not row:
        return jsonify({"error": "Гексагон не найден"}), 404

    # Не принимаем оценки для водных зон
    if row.get("is_water"):
        return jsonify({"error": "Нельзя оценить водную зону"}), 400

    add_feedback(h3_index, label)
    logger.info(f"Оценка сохранена: {h3_index}, label={label}")

    threading.Thread(target=maybe_retrain, daemon=True).start()

    last_id         = get_last_feedback_id()
    next_retrain_in = max(0, RETRAIN_THRESHOLD - (last_id - last_retrain_id))
    return jsonify({
        "status":         "ok",
        "message":        "Оценка сохранена",
        "next_retrain_in": next_retrain_in,
    })


@app.route("/api/stats")
def stats():
    """Сводная статистика из in-memory кеша (без обращения к БД)."""
    scores = list(score_cache.values())
    total  = len(scores)
    # Один вызов get_last_feedback_id() вместо двух
    last_id         = get_last_feedback_id()
    next_retrain_in = max(0, RETRAIN_THRESHOLD - (last_id - last_retrain_id))
    # Не считаем водные зоны в "высокий потенциал"
    return jsonify({
        "total_hexagons":  total,
        "avg_score":       round(sum(scores) / total, 1) if total else 0,
        "high_potential":  sum(1 for s in scores if s >= 70),
        "model_ready":     model is not None,
        "feedback_count":  last_id,
        "next_retrain_in": next_retrain_in,
    })


# ── Запуск ────────────────────────────────────────────────────────────────────

def startup():
    os.makedirs(os.path.join(os.path.dirname(__file__), "logs"), exist_ok=True)
    init_db()
    load_model()
    recompute_scores()


if __name__ == "__main__":
    startup()
    app.run(debug=False, port=5000, host="0.0.0.0")
