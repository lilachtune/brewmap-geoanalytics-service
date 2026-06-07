"""
Первичное обучение модели RandomForest на синтетических данных.

Запуск: python model/train_initial.py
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
from database.db import get_all_features
from model.scoring import university_proximity, compute_score

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)
logger = logging.getLogger(__name__)

MODEL_PATH        = os.path.join(os.path.dirname(__file__), "model.pkl")
FEATURE_COLS_PATH = os.path.join(os.path.dirname(__file__), "feature_columns.json")

# Зафиксированный порядок признаков — должен совпадать с feature_columns.json
FEATURE_COLUMNS = [
    "coffee_shops_count",
    "residential_buildings",
    "bus_stops_count",
    "atm_count",
    "university_proximity",
    "office_buildings",
]

N_SYNTHETIC = 200   # количество синтетических точек для якоря


def generate_synthetic_data(n=200, seed=42):
    """Генерирует n синтетических примеров со случайными признаками."""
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
    return pd.DataFrame(rows)


def build_training_data():
    """
    Объединяет реальные OSM-данные (не вода) с синтетическими.
    Водные гексагоны исключаются — у них нет смысла предсказывать score.
    """
    real_rows = get_all_features()
    records   = []

    for r in real_rows:
        # Пропускаем водные зоны
        if r.get("is_water"):
            continue
        dist = r.get("university_distance", 9999) or 9999
        records.append({
            "coffee_shops_count":    r.get("coffee_shops_count", 0) or 0,
            "residential_buildings": r.get("residential_buildings", 0) or 0,
            "bus_stops_count":       r.get("bus_stops_count", 0) or 0,
            "atm_count":             r.get("atm_count", 0) or 0,
            "university_distance":   dist,
            "university_proximity":  university_proximity(dist),
            "office_buildings":      r.get("office_buildings", 0) or 0,
        })

    df_real = (
        pd.DataFrame(records)
        if records
        else pd.DataFrame(columns=FEATURE_COLUMNS + ["university_distance"])
    )
    df_synthetic = generate_synthetic_data(n=N_SYNTHETIC)

    # Если реальных данных мало — добавляем ещё синтетических
    if len(df_real) < N_SYNTHETIC:
        extra = generate_synthetic_data(n=N_SYNTHETIC - len(df_real), seed=123)
        df_combined = pd.concat([df_real, extra], ignore_index=True)
    else:
        df_combined = pd.concat([df_real, df_synthetic], ignore_index=True)

    df_combined["score"] = df_combined.apply(compute_score, axis=1)
    return df_combined


def train(df):
    """Обучает RandomForestRegressor и выводит R² на валидационной выборке."""
    X = df[FEATURE_COLUMNS].values
    y = df["score"].values

    X_train, X_val, y_train, y_val = train_test_split(
        X, y, test_size=0.2, random_state=42
    )

    model = RandomForestRegressor(
        n_estimators=100,
        max_depth=8,
        random_state=42,
        n_jobs=-1
    )
    model.fit(X_train, y_train)

    r2 = r2_score(y_val, model.predict(X_val))
    logger.info(f"R² на валидации (20%): {r2:.4f}")
    return model


def main():
    os.makedirs(os.path.dirname(MODEL_PATH), exist_ok=True)

    logger.info("Формирую обучающую выборку...")
    df = build_training_data()
    logger.info(f"Всего примеров: {len(df)}")

    logger.info("Обучаю RandomForestRegressor...")
    model = train(df)

    joblib.dump(model, MODEL_PATH)
    logger.info(f"Модель сохранена: {MODEL_PATH}")

    with open(FEATURE_COLS_PATH, "w") as f:
        json.dump(FEATURE_COLUMNS, f)
    logger.info(f"Список признаков сохранён: {FEATURE_COLS_PATH}")


if __name__ == "__main__":
    main()
