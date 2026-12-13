# BrewMap — Geoanalytics Web Service

**BrewMap** is a geospatial analytics web service for evaluating the commercial potential of opening a coffee shop across Vladivostok using H3 hexagonal grids, OpenStreetMap features, and machine learning with crowdsourced feedback retraining.

## Features

- **Hexagonal Spatial Grid (`H3`)**: Divides the city area into H3 hexagons, identifies water zones and island/peninsula areas, and renders an interactive color-coded heatmap (`0` red → `50` yellow → `100` green).
- **OSM Feature Extraction (`data/osm_features.py`)**: Extracts urban infrastructure signals per hexagon via Overpass API (`overpy`):
  - Existing coffee shops count (`coffee_shops_count`)
  - Residential buildings count (`residential_buildings`)
  - Bus stops count (`bus_stops_count`)
  - ATMs count (`atm_count`)
  - Proximity to universities (`university_distance` → `university_proximity`)
  - Office buildings count (`office_buildings`)
- **ML Scoring & Automatic Retraining (`model/`)**:
  - Uses a `scikit-learn` model (`model/model.pkl`) trained on spatial features (`model/train_initial.py`).
  - Collects user feedback (`0` or `1` labels) and automatically triggers background retraining (`model/retrain.py`) every 10 new evaluations (`RETRAIN_THRESHOLD = 10`), then reloads the model and invalidates cached scores.
- **SQLite Persistence (`database/db.py`)**: Stores hexagon features, water flags, predicted scores, and feedback history in `database/geodata.db`.

## API Endpoints

- `GET /` — Interactive web map UI (`templates/index.html`).
- `GET /api/heatmap` — Cached GeoJSON `FeatureCollection` of all hexagons with `score`, `color`, `is_water`, and `is_island`.
- `GET /api/features/<h3_index>` — Detailed breakdown of factors and score for a single H3 hexagon.
- `POST /api/feedback` — Submits a crowdsource rating (`{"h3_index": "...", "label": 0 | 1}`) and triggers retraining when threshold is reached.
- `GET /api/stats` — Summary statistics (`total_hexagons`, `avg_score`, `high_potential`, `model_ready`, `feedback_count`, `next_retrain_in`).

## Tech Stack

- **Backend**: Python, Flask, Flask-CORS
- **ML & Data**: scikit-learn, joblib, NumPy, Pandas
- **Geospatial**: `h3`, `shapely`, `overpy` (OpenStreetMap Overpass API)
- **Database**: SQLite

## Getting Started

```bash
git clone https://github.com/lilachtune/brewmap-geoanalytics-service.git
cd brewmap-geoanalytics-service

pip install -r requirements.txt
python app.py
```

The service starts on `http://localhost:5000`.
