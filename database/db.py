import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "geodata.db")


def get_connection():
    """Возвращает соединение с row_factory для обращения к полям по имени."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Создаёт таблицы и выполняет миграции для существующих БД."""
    conn = get_connection()
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS features (
            h3_index              TEXT    PRIMARY KEY,
            lat                   REAL,
            lng                   REAL,
            coffee_shops_count    INTEGER DEFAULT 0,
            residential_buildings INTEGER DEFAULT 0,
            bus_stops_count       INTEGER DEFAULT 0,
            atm_count             INTEGER DEFAULT 0,
            university_distance   REAL    DEFAULT 9999,
            office_buildings      INTEGER DEFAULT 0,
            score                 REAL,
            is_water              INTEGER DEFAULT 0
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS feedbacks (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            h3_index   TEXT,
            label      INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(h3_index) REFERENCES features(h3_index)
        )
    """)

    # Миграция: добавляем is_water для уже существующих БД
    try:
        c.execute("ALTER TABLE features ADD COLUMN is_water INTEGER DEFAULT 0")
        conn.commit()
        print("[БД] Миграция: добавлен столбец is_water")
    except Exception:
        pass  # столбец уже существует

    conn.commit()
    conn.close()
    print(f"[БД] Инициализирована: {DB_PATH}")


def upsert_feature(h3_index, lat, lng, features: dict, score=None, is_water=0):
    """Вставляет или обновляет запись признаков гексагона."""
    conn = get_connection()
    c = conn.cursor()
    c.execute("""
        INSERT INTO features (
            h3_index, lat, lng,
            coffee_shops_count, residential_buildings, bus_stops_count,
            atm_count, university_distance, office_buildings, score, is_water
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(h3_index) DO UPDATE SET
            lat=excluded.lat,
            lng=excluded.lng,
            coffee_shops_count=excluded.coffee_shops_count,
            residential_buildings=excluded.residential_buildings,
            bus_stops_count=excluded.bus_stops_count,
            atm_count=excluded.atm_count,
            university_distance=excluded.university_distance,
            office_buildings=excluded.office_buildings,
            score=excluded.score,
            is_water=excluded.is_water
    """, (
        h3_index, lat, lng,
        features.get("coffee_shops_count", 0),
        features.get("residential_buildings", 0),
        features.get("bus_stops_count", 0),
        features.get("atm_count", 0),
        features.get("university_distance", 9999),
        features.get("office_buildings", 0),
        score,
        int(is_water),
    ))
    conn.commit()
    conn.close()


def delete_feature(h3_index):
    """Удаляет запись гексагона (для повторного расчёта признаков)."""
    conn = get_connection()
    conn.execute("DELETE FROM features WHERE h3_index=?", (h3_index,))
    conn.commit()
    conn.close()


def get_all_features():
    """Возвращает все строки таблицы features как список словарей."""
    conn = get_connection()
    rows = conn.execute("SELECT * FROM features").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_feature_by_h3(h3_index):
    """Возвращает одну строку по h3_index или None."""
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM features WHERE h3_index=?", (h3_index,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def add_feedback(h3_index, label):
    """Записывает оценку краудсорсера."""
    conn = get_connection()
    conn.execute(
        "INSERT INTO feedbacks (h3_index, label) VALUES (?, ?)", (h3_index, label)
    )
    conn.commit()
    conn.close()


def get_all_feedbacks():
    """Возвращает все оценки из таблицы feedbacks."""
    conn = get_connection()
    rows = conn.execute("SELECT * FROM feedbacks").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_last_feedback_id():
    """Возвращает MAX(id) таблицы feedbacks (0 если пусто)."""
    conn = get_connection()
    row = conn.execute("SELECT MAX(id) FROM feedbacks").fetchone()
    conn.close()
    return row[0] or 0


def update_water_status(h3_index, is_water: bool):
    """Устанавливает флаг водной зоны для гексагона."""
    conn = get_connection()
    conn.execute(
        "UPDATE features SET is_water=? WHERE h3_index=?",
        (int(is_water), h3_index)
    )
    conn.commit()
    conn.close()


def get_water_hexagons():
    """Возвращает список h3_index всех водных гексагонов."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT h3_index FROM features WHERE is_water=1"
    ).fetchall()
    conn.close()
    return [r["h3_index"] for r in rows]


def zero_water_features(h3_index):
    """Обнуляет все OSM-признаки водного гексагона (bounding box мог захватить берег)."""
    conn = get_connection()
    conn.execute("""
        UPDATE features SET
            coffee_shops_count    = 0,
            residential_buildings = 0,
            bus_stops_count       = 0,
            atm_count             = 0,
            university_distance   = 9999,
            office_buildings      = 0,
            is_water              = 1
        WHERE h3_index = ?
    """, (h3_index,))
    conn.commit()
    conn.close()
