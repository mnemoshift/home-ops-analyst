import argparse
import os
import signal
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, Field

load_dotenv()

SOLPLANET_HOST = os.getenv("SOLPLANET_HOST", "http://192.168.200.200:8484")
SOLPLANET_SN = os.getenv("SOLPLANET_SN", "")

DEFAULT_DB_PATH = Path(os.getenv("DB_PATH", "data/home_ops.db"))

class InverterRaw(BaseModel):
    pac: int
    tmp: int
    fac: int
    etd: int
    err: int
    vac: list[int] = Field(min_length=3)

class MeterRaw(BaseModel):
    pac: int

class BatteryRaw(BaseModel):
    ppv: int
    etdpv: int
    soc: int
    soh: int
    pb: int
    tb: int
    vb: int

class SolarMetricRecord(BaseModel):
    recorded_at: str
    pv_power_w: float
    inverter_power_w: float
    grid_power_w: float
    battery_power_w: float
    battery_soc_pct: float
    battery_soh_pct: float
    battery_temp_c: float
    battery_voltage_v: float
    inverter_temp_c: float
    grid_freq_hz: float
    grid_v_l1: float
    grid_v_l2: float
    grid_v_l3: float
    pv_energy_today_kwh: float
    inverter_energy_today_kwh: float
    inverter_error_code: int

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS solar_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at TEXT NOT NULL,
    pv_power_w REAL NOT NULL,
    inverter_power_w REAL NOT NULL,
    grid_power_w REAL NOT NULL,
    battery_power_w REAL NOT NULL,
    battery_soc_pct REAL NOT NULL,
    battery_soh_pct REAL NOT NULL,
    battery_temp_c REAL NOT NULL,
    battery_voltage_v REAL NOT NULL,
    inverter_temp_c REAL NOT NULL,
    grid_freq_hz REAL NOT NULL,
    grid_v_l1 REAL NOT NULL,
    grid_v_l2 REAL NOT NULL,
    grid_v_l3 REAL NOT NULL,
    pv_energy_today_kwh REAL NOT NULL,
    inverter_energy_today_kwh REAL NOT NULL,
    inverter_error_code INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_solar_metrics_recorded_at
    ON solar_metrics (recorded_at);
"""

def init_db(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.executescript(CREATE_TABLE_SQL)
    conn.commit()

def fetch_device(client: httpx.Client, device: int) -> dict[str, Any]:
    sn = os.getenv("SOLPLANET_SN", SOLPLANET_SN).strip()
    if not sn:
        raise RuntimeError("SOLPLANET_SN is not set. Configure SOLPLANET_SN in .env.")
    url = f"{SOLPLANET_HOST}/getdevdata.cgi"
    response = client.get(url, params={"device": device, "sn": sn})
    response.raise_for_status()
    return response.json()

def collect_snapshot(client: httpx.Client) -> SolarMetricRecord:
    inv = InverterRaw.model_validate(fetch_device(client, 2))
    meter = MeterRaw.model_validate(fetch_device(client, 3))
    bat = BatteryRaw.model_validate(fetch_device(client, 4))
    return SolarMetricRecord(
        recorded_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        pv_power_w=float(bat.ppv),
        inverter_power_w=float(inv.pac),
        grid_power_w=float(meter.pac),
        battery_power_w=float(bat.pb),
        battery_soc_pct=float(bat.soc),
        battery_soh_pct=float(bat.soh),
        battery_temp_c=bat.tb / 10.0,
        battery_voltage_v=bat.vb / 100.0,
        inverter_temp_c=inv.tmp / 10.0,
        grid_freq_hz=inv.fac / 100.0,
        grid_v_l1=inv.vac[0] / 10.0,
        grid_v_l2=inv.vac[1] / 10.0,
        grid_v_l3=inv.vac[2] / 10.0,
        pv_energy_today_kwh=bat.etdpv / 10.0,
        inverter_energy_today_kwh=inv.etd / 10.0,
        inverter_error_code=inv.err,
    )

def insert_record(conn: sqlite3.Connection, rec: SolarMetricRecord) -> None:
    data = rec.model_dump()
    cols = ", ".join(data.keys())
    placeholders = ", ".join(f":{k}" for k in data)
    conn.execute(f"INSERT INTO solar_metrics ({cols}) VALUES ({placeholders})", data)
    conn.commit()

def main() -> None:
    # startup parameters
    parser = argparse.ArgumentParser(description="Collect Solplanet solar metrics to SQLite.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--interval", type=int, default=10, help="Seconds between samples")
    parser.add_argument("--count", type=int, default=1, help="Number of samples (0 = infinite)")
    args = parser.parse_args()

    # graceful shutdown on SIGINT/SIGTERM
    stop_requested = False
    def _handle_stop(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True
    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGTERM, _handle_stop)

    # prepare database and start collection loop
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.db) as conn, httpx.Client(timeout=5.0) as client:

        #Create the table if it doesn't exist
        init_db(conn)
        collected = 0
        #Data collection loop
        while not stop_requested and (args.count == 0 or collected < args.count):
            rec = collect_snapshot(client)
            insert_record(conn, rec)
            collected += 1
            print(
                f"[{collected}] {rec.recorded_at} | PV={rec.pv_power_w}W "
                f"Grid={rec.grid_power_w}W SoC={rec.battery_soc_pct}% "
                f"V_L1={rec.grid_v_l1}V"
            )
            if args.count == 0 or collected < args.count:
                time.sleep(args.interval)
if __name__ == "__main__":
    main()