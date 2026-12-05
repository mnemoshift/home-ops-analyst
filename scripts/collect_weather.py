import argparse
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel

OPEN_METEO_URL = os.getenv("OPEN_METEO_URL", "https://api.open-meteo.com/v1/forecast")
DEFAULT_DB_PATH = "data/home_ops.db"

class HourlyPayload(BaseModel):
    time: list[str]
    temperature_2m: list[float | None]
    cloud_cover: list[float | None]
    shortwave_radiation: list[float | None]
    direct_radiation: list[float | None]


class OpenMeteoResponse(BaseModel):
    hourly: HourlyPayload


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS weather_hourly (
    recorded_at TEXT PRIMARY KEY,
    temperature_c REAL,
    cloud_cover_pct REAL,
    shortwave_radiation_wm2 REAL,
    direct_radiation_wm2 REAL,
    is_forecast INTEGER NOT NULL
);
"""

UPSERT_SQL = """
INSERT INTO weather_hourly (
    recorded_at,
    temperature_c,
    cloud_cover_pct,
    shortwave_radiation_wm2,
    direct_radiation_wm2,
    is_forecast
) VALUES (?, ?, ?, ?, ?, ?)
ON CONFLICT(recorded_at) DO UPDATE SET
    temperature_c = excluded.temperature_c,
    cloud_cover_pct = excluded.cloud_cover_pct,
    shortwave_radiation_wm2 = excluded.shortwave_radiation_wm2,
    direct_radiation_wm2 = excluded.direct_radiation_wm2,
    is_forecast = excluded.is_forecast;
"""


def fetch_weather(lat: float, lon: float, past_days: int, forecast_days: int) -> OpenMeteoResponse:
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "temperature_2m,cloud_cover,shortwave_radiation,direct_radiation",
        "past_days": past_days,
        "forecast_days": forecast_days,
        "timezone": "UTC",
    }
    with httpx.Client(timeout=15.0) as client:
        response = client.get(OPEN_METEO_URL, params=params)
        response.raise_for_status()
        return OpenMeteoResponse.model_validate(response.json())


def save_weather(conn: sqlite3.Connection, payload: HourlyPayload) -> int:
    now_utc = datetime.now(timezone.utc)
    rows = []
    for i, ts_str in enumerate(payload.time):
        dt = datetime.fromisoformat(ts_str).replace(tzinfo=timezone.utc)
        rows.append(
            (
                dt.isoformat(timespec="seconds"),
                payload.temperature_2m[i],
                payload.cloud_cover[i],
                payload.shortwave_radiation[i],
                payload.direct_radiation[i],
                1 if dt > now_utc else 0,
            )
        )
    conn.executemany(UPSERT_SQL, rows)
    conn.commit()
    return len(rows)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Collect Open-Meteo hourly weather to SQLite.")
    parser.add_argument("--db", type=Path, default=Path(os.getenv("DB_PATH", DEFAULT_DB_PATH)))
    parser.add_argument("--lat", type=float, default=float(os.getenv("WEATHER_LAT", "50.0647")))
    parser.add_argument("--lon", type=float, default=float(os.getenv("WEATHER_LON", "19.9450")))
    parser.add_argument("--past-days", type=int, default=14)
    parser.add_argument("--forecast-days", type=int, default=2)
    args = parser.parse_args()

    data = fetch_weather(args.lat, args.lon, args.past_days, args.forecast_days)
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.db) as conn:
        conn.executescript(CREATE_TABLE_SQL)
        count = save_weather(conn, data.hourly)

    print(f"Upserted {count} hourly weather rows into {args.db} (lat={args.lat}, lon={args.lon})")


if __name__ == "__main__":
    main()