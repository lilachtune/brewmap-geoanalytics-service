"""Общая логика вычисления score для обучения и переобучения модели."""
import numpy as np


def university_proximity(dist_m):
    """
    Нелинейное преобразование расстояния до вуза.
    Близость ~ 1 на расстояниях < 500м; ~ 0.1 на 5+ км.
    """
    # Нормализуем так: d=100м → 0.5, d=500м → 0.17, d=5000м → 0.02
    return 1.0 / (1.0 + (dist_m or 10000) / 250.0)


def compute_score(row):
    """
    Экспертная формула для оценки перспективности открытия кофейни.
    Базируется на реальных факторах успеха кофеен во Владивостоке.
    """
    # Признаки с логарифмической нормализацией (лучше учитывает насыщение)
    # log(1+x) / log(1+max) нормализует к [0, 1]
    coffee_norm = np.log1p(row["coffee_shops_count"]) / np.log1p(100)    # макс ~100
    res_norm    = np.log1p(row["residential_buildings"]) / np.log1p(400) # макс ~400
    bus_norm    = np.log1p(row["bus_stops_count"]) / np.log1p(15)        # макс ~15
    atm_norm    = np.log1p(row["atm_count"]) / np.log1p(10)              # макс ~10
    office_norm = np.log1p(row["office_buildings"]) / np.log1p(50)       # макс ~50
    univ_prox   = row["university_proximity"]

    # Расчёт базового score на основе факторов
    # Жилая застройка — главный фактор (50% веса)
    score = 50 * res_norm

    # Остановки — хорошее место для кофейни (20% веса)
    score += 20 * bus_norm

    # Кофейни — небольшой минус за конкуренцию, но не критично (5% штраф)
    score -= 5 * min(coffee_norm, 1.0)

    # Банкоматы — признак деловой активности (10% веса)
    score += 10 * atm_norm

    # Офисные здания — народ на работе (10% веса)
    score += 10 * office_norm

    # Близость к вузам — дополнительный фактор (5% веса)
    score += 5 * univ_prox

    # Без штрафа и случайного шума — детерминированный результат
    return float(np.clip(score, 0, 100))
