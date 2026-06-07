"""
Дообучение модели на оценках краудсорсеров.
Запускается автоматически из app.py после каждых 10 новых фидбеков.
"""
import sys
import os
import json
import logging
import numpy as np
import pandas as pd
import joblib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import train_test_split
from sklearn.metrics import r2_score
from database.db import get_all_feedbacks, get_feature_by_h3
from model.scoring import university_proximity, compute_score

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[
        logging.FileHandler(
            os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs", "retrain.log")
        ),
        logging.StreamHandler(),
    ]
)
logger = logging.getLogger(__name__)

MODEL_PATH        = os.path.join(os.path.dirname(__file__), "model.pkl")
FEATURE_COLS_PATH = os.path.join(os.path.dirname(__file__), "feature_columns.json")

FEATURE_COLUMNS = [
    "coffee_shops_count",
    "residential_buildings",
    "bus_stops_count",
    "atm_count",
    "university_proximity",
    "office_buildings",
]

N_SYNTHETIC = 50   # уменьшил синтетический якорь — даём приоритет реальным фидбекам


def generate_synthetic_data(n=200, seed=42):
    """Синтетические данные для стабилизации обучения при малом числе фидбеков."""
    rng  = np.random.default_rng(seed)
    rows = []
    for _ in range(n):
        dist = float(rng.uniform(100, 10_000))
        rows.append({
            "coffee_shops_count":    int(rng.integers(0, 15)),
            "residential_buildings": int(rng.integers(0, 80)),
            "bus_stops_count":       int(rng.integers(0, 8)),
            "atm_count":             int(rng.integers(0, 8)),
            "university_distance":   dist,
            "university_proximity":  university_proximity(dist),
            "office_buildings":      int(rng.integers(0, 30)),
        })
    df = pd.DataFrame(rows)
    df["score"] = df.apply(compute_score, axis=1)
    return df


def main():
    feedbacks = get_all_feedbacks()
    logger.info(f"Всего оценок в БД: {len(feedbacks)}")

    records = []
    for fb in feedbacks:
        feat = get_feature_by_h3(fb["h3_index"])
        if feat is None:
            continue
        # Пропускаем оценки водных зон (не должны попасть через API, но на всякий случай)
        if feat.get("is_water"):
            continue
        dist = feat.get("university_distance", 9999) or 9999
        records.append({
            "coffee_shops_count":    feat.get("coffee_shops_count", 0) or 0,
            "residential_buildings": feat.get("residential_buildings", 0) or 0,
            "bus_stops_count":       feat.get("bus_stops_count", 0) or 0,
            "atm_count":             feat.get("atm_count", 0) or 0,
            "university_proximity":  university_proximity(dist),
            "office_buildings":      feat.get("office_buildings", 0) or 0,
            # label=1 → «Зашёл бы» → score=100; label=0 → score=0
            "score": 100.0 if fb["label"] == 1 else 0.0,
        })

    df_feedback  = pd.DataFrame(records) if records else pd.DataFrame()
    df_synthetic = generate_synthetic_data(n=N_SYNTHETIC)

    # 200 синтетических точек — якорь, предотвращающий вырождение модели
    # к двум значениям (0 и 100) при малом числе реальных оценок
    if len(df_feedback) > 0:
        df_combined = pd.concat([df_feedback, df_synthetic], ignore_index=True)
    else:
        df_combined = df_synthetic

    logger.info(
        f"Обучаю на {len(df_combined)} примерах "
        f"({len(df_feedback)} реальных + {len(df_synthetic)} синтетических)"
    )

    X = df_combined[FEATURE_COLUMNS].values
    y = df_combined["score"].values

    if len(X) < 5:
        logger.warning("Недостаточно данных для переобучения. Пропускаю.")
        return

    # Сбор весов: реальные фидбеки важнее синтетики
    weights = np.ones(len(df_combined), dtype=float)
    if len(df_feedback) > 0:
        weights[:len(df_feedback)] = 10.0

    X_train, X_test, y_train, y_test, w_train, w_test = train_test_split(
        X, y, weights, test_size=0.2, random_state=42
    )

    model = RandomForestRegressor(
        n_estimators=100,
        max_depth=8,
        random_state=42,
        n_jobs=-1
    )
    model.fit(X_train, y_train, sample_weight=w_train)

    r2 = r2_score(y_test, model.predict(X_test))
    logger.info(f"R² на тесте (20%): {r2:.4f}")

    joblib.dump(model, MODEL_PATH)
    logger.info(f"Новая модель сохранена: {MODEL_PATH}")


if __name__ == "__main__":
    main()
