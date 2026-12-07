import json
import os
import sqlite3
import statistics
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from google.adk.tools import ToolContext

from .solplanet import (
    WEEKDAY_TO_SOLPLANET_KEY,
    build_discharge_slots_for_hours,
    fetch_inverter_state,
    pack_day_slots,
    push_inverter_define,
)

DB_PATH = Path(os.getenv("DB_PATH", "data/home_ops.db"))

def get_database_schema() -> dict[str, Any]:
    """Return all tables and their columns from the Home Ops SQLite database."""
    if not DB_PATH.exists():
        return {"status": "error", "message": f"Database not found at {DB_PATH}"}
    
    with sqlite3.connect(DB_PATH) as conn:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        schema: dict[str, list[dict[str, str]]] = {}
        for table in tables:
            cols = conn.execute(f"PRAGMA table_info({table})").fetchall()
            schema[table] = [{"name": c[1], "type": c[2]} for c in cols]
    return {"status": "ok", "tables": schema}


def run_sql_query(query: str, tool_context: ToolContext) -> dict[str, Any]:
    """Execute a read-only SQL query and store full rows in temporary session state.
    Args:
        query: SQL SELECT query to execute against Home Ops SQLite DB.
    """
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.execute(query)
        rows = [dict(row) for row in cursor.fetchall()]
        columns = [desc[0] for desc in cursor.description] if cursor.description else []
    # Przekazanie surowych danych przez state (poza promptem LLM!)
    tool_context.state["temp:last_query_rows"] = rows
    tool_context.state["temp:last_query_columns"] = columns
    return {
        "status": "ok",
        "row_count": len(rows),
        "columns": columns,
        "sample_rows": rows if len(rows) <= 25 else rows[:3],
    }


def compute_column_stats(column_name: str, tool_context: ToolContext) -> dict[str, Any]:
    """Compute descriptive statistics for a numeric column from the last SQL query result.
    Args:
        column_name: Name of the numeric column present in the last query result.
    """
    rows: list[dict[str, Any]] = tool_context.state.get("temp:last_query_rows", [])
    if not rows:
        return {
            "status": "error",
            "message": "No query results in state. Run run_sql_query first.",
        }
    values = [
        float(r[column_name])
        for r in rows
        if column_name in r and r[column_name] is not None
    ]
    if not values:
        return {
            "status": "error",
            "message": f"Column '{column_name}' has no numeric values in last query.",
        }
    return {
        "status": "ok",
        "column": column_name,
        "count": len(values),
        "min": min(values),
        "max": max(values),
        "mean": round(statistics.mean(values), 3),
        "median": round(statistics.median(values), 3),
        "stdev": round(statistics.stdev(values), 3) if len(values) > 1 else 0.0,
    }


def compute_correlation(
    column_x: str,
    column_y: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Compute Pearson correlation between two numeric columns from the last SQL query result.

    Args:
        column_x: Name of the first numeric column in the last query result.
        column_y: Name of the second numeric column in the last query result.
    """
    rows: list[dict[str, Any]] = tool_context.state.get("temp:last_query_rows", [])
    if not rows:
        return {
            "status": "error",
            "message": "No query results in state. Run run_sql_query first.",
        }

    pairs = [
        (float(r[column_x]), float(r[column_y]))
        for r in rows
        if column_x in r
        and column_y in r
        and r[column_x] is not None
        and r[column_y] is not None
    ]
    if len(pairs) < 2:
        return {
            "status": "error",
            "message": f"Need at least 2 valid numeric pairs for '{column_x}' and '{column_y}'.",
        }

    xs, ys = zip(*pairs)
    if len(set(xs)) < 2 or len(set(ys)) < 2:
        return {
            "status": "ok",
            "column_x": column_x,
            "column_y": column_y,
            "pair_count": len(pairs),
            "pearson_r": None,
            "note": "Constant values in at least one column; correlation is undefined.",
        }

    r = statistics.correlation(xs, ys)
    return {
        "status": "ok",
        "column_x": column_x,
        "column_y": column_y,
        "pair_count": len(pairs),
        "pearson_r": round(r, 4),
    }

TARIFF_CONFIG_PATH = Path("config/tariff_g13.json")


def evaluate_g13_arbitrage(
    battery_efficiency: float | None = None,
    offpeak_pln_kwh: float | None = None,
    peak_morning_pln_kwh: float | None = None,
    peak_afternoon_pln_kwh: float | None = None,
) -> dict[str, Any]:
    """Evaluate if charging the home battery from the grid in G13 off-peak is profitable.

    Loads Tauron G13 tariff zones, summer/winter schedule, and default battery round-trip
    efficiency from config/tariff_g13.json. Optional arguments allow what-if analysis.

    Args:
        battery_efficiency: Override round-trip battery efficiency (0.1 to 1.0, e.g. 0.88).
        offpeak_pln_kwh: Override G13 off-peak total price [PLN/kWh].
        peak_morning_pln_kwh: Override G13 morning peak total price [PLN/kWh].
        peak_afternoon_pln_kwh: Override G13 afternoon peak total price [PLN/kWh].
    """
    if not TARIFF_CONFIG_PATH.exists():
        return {"status": "error", "message": f"Tariff config not found at {TARIFF_CONFIG_PATH}"}

    cfg = json.loads(TARIFF_CONFIG_PATH.read_text(encoding="utf-8"))
    zones = cfg["zones"]

    offpeak = offpeak_pln_kwh if offpeak_pln_kwh is not None else float(zones["offpeak"]["total_pln_kwh"])
    peak_am = (
        peak_morning_pln_kwh
        if peak_morning_pln_kwh is not None
        else float(zones["peak_morning"]["total_pln_kwh"])
    )
    peak_pm = (
        peak_afternoon_pln_kwh
        if peak_afternoon_pln_kwh is not None
        else float(zones["peak_afternoon"]["total_pln_kwh"])
    )
    eff = (
        battery_efficiency
        if battery_efficiency is not None
        else float(cfg.get("battery_round_trip_efficiency", 0.88))
    )

    if not (0.1 <= eff <= 1.0):
        return {"status": "error", "message": "battery_efficiency must be between 0.1 and 1.0."}

    month = date.today().month
    season = "summer" if month in cfg["schedule_local_time"]["summer"]["months"] else "winter"
    effective_stored_cost = round(offpeak / eff, 4)
    margin_am = round(peak_am - effective_stored_cost, 4)
    margin_pm = round(peak_pm - effective_stored_cost, 4)

    return {
        "status": "ok",
        "tariff": cfg["tariff_name"],
        "active_season": season,
        "workday_schedule": cfg["schedule_local_time"][season]["workdays"],
        "weekends_and_holidays": "offpeak (all day)",
        "inputs": {
            "offpeak_pln_kwh": offpeak,
            "peak_morning_pln_kwh": peak_am,
            "peak_afternoon_pln_kwh": peak_pm,
            "battery_efficiency": eff,
        },
        "effective_stored_cost_pln_kwh": effective_stored_cost,
        "morning_peak_margin_pln_kwh": margin_am,
        "afternoon_peak_margin_pln_kwh": margin_pm,
        "profitable_for_morning_peak": margin_am > 0,
        "profitable_for_afternoon_peak": margin_pm > 0,
    }

def build_daily_energy_plan(
    target_date: str | None = None,
    backup_soc_floor_pct: int = 30,
) -> dict[str, Any]:
    """Build a deterministic daily energy plan combining Tauron G13, Open-Meteo weather, and PSE RCE.

    Strictly separates import billing (Tauron G13 tariff) from export billing (PSE RCE spot prices).

    Args:
        target_date: Date in YYYY-MM-DD format. Defaults to tomorrow if PSE RCE prices exist, else today.
        backup_soc_floor_pct: Minimum battery SoC [%] reserved for power outages (default 30).
    """
    if not TARIFF_CONFIG_PATH.exists():
        return {"status": "error", "message": f"Tariff config not found at {TARIFF_CONFIG_PATH}"}

    cfg = json.loads(TARIFF_CONFIG_PATH.read_text(encoding="utf-8"))

    with sqlite3.connect(DB_PATH, timeout=10.0) as conn:
        if target_date:
            plan_date = date.fromisoformat(target_date)
        else:
            tomorrow = date.today() + timedelta(days=1)
            has_tomorrow = conn.execute(
                "SELECT 1 FROM pse_rce_prices WHERE business_date = ? LIMIT 1",
                (tomorrow.isoformat(),),
            ).fetchone()
            plan_date = tomorrow if has_tomorrow else date.today()

        date_str = plan_date.isoformat()

        # 1. Pogoda (Open-Meteo, UTC)
        weather_rows = conn.execute(
            """
            SELECT substr(recorded_at, 12, 5) AS hour_utc,
                   shortwave_radiation_wm2,
                   cloud_cover_pct,
                   temperature_c
            FROM weather_hourly
            WHERE substr(recorded_at, 1, 10) = ?
            ORDER BY recorded_at
            """,
            (date_str,),
        ).fetchall()

        # 2. Ceny eksportu RCE (PSE, czas lokalny — agregacja godzinowa)
        rce_rows = conn.execute(
            """
            SELECT substr(local_period, 1, 2) || ':00' AS hour_local,
                   round(avg(rce_pln_kwh), 4) AS avg_rce_pln_kwh
            FROM pse_rce_prices
            WHERE business_date = ?
            GROUP BY substr(local_period, 1, 2)
            ORDER BY avg_rce_pln_kwh ASC
            """,
            (date_str,),
        ).fetchall()

    # 3. Strefy G13 (sezon + dzień roboczy vs weekend)
    season = "summer" if plan_date.month in cfg["schedule_local_time"]["summer"]["months"] else "winter"
    is_weekend = plan_date.weekday() >= 5
    day_type = "weekend" if is_weekend else "workday"
    zones = cfg["zones"]
    eff = float(cfg.get("battery_round_trip_efficiency", 0.88))
    offpeak_price = float(zones["offpeak"]["total_pln_kwh"])
    stored_cost = round(offpeak_price / eff, 4)

    if is_weekend:
        battery_g13_plan = {
            "grid_arbitrage_recommended": False,
            "reason": "Weekend — cała doba w taniej strefie G13 (Strefa 4). Ładuj baterię tylko z nadwyżek PV.",
            "backup_soc_floor_pct": backup_soc_floor_pct,
        }
        heat_pump_plan = {
            "cwu_window_local": "12:00-15:00 (najcieplejsze powietrze = najwyższe COP, cała doba tania G13)",
            "co_peak_avoidance": "Brak szczytów G13 w weekend.",
        }
    else:
        workday_sched = cfg["schedule_local_time"][season]["workdays"]
        offpeak_windows = [f"{w['start']}-{w['end']}" for w in workday_sched if w["zone"] == "offpeak"]
        peak_pm = [f"{w['start']}-{w['end']}" for w in workday_sched if w["zone"] == "peak_afternoon"]
        peak_am = [f"{w['start']}-{w['end']}" for w in workday_sched if w["zone"] == "peak_morning"]

        battery_g13_plan = {
            "grid_arbitrage_recommended": True,
            "effective_stored_cost_pln_kwh": stored_cost,
            "charge_from_grid_windows_local": offpeak_windows,
            "discharge_priority_windows_local": peak_pm + peak_am,
            "backup_soc_floor_pct": backup_soc_floor_pct,
            "note": (
                f"Ładuj baterię w Strefie 4 ({offpeak_price} zł/kWh) i rozładowuj w szczycie popołudniowym "
                f"({zones['peak_afternoon']['total_pln_kwh']} zł/kWh) oraz porannym "
                f"({zones['peak_morning']['total_pln_kwh']} zł/kWh), trzymając rezerwę {backup_soc_floor_pct}%."
            ),
        }
        cwu_win = "13:00-16:00" if season == "winter" else "13:00-19:00"
        heat_pump_plan = {
            "cwu_window_local": f"{cwu_win} (tania Strefa 4 + najwyższa temp. powietrza = najlepsze COP)",
            "co_peak_avoidance": f"Ogranicz/obniż krzywą grzewczą w najdroższym szczycie {', '.join(peak_pm)}.",
        }

    # 4. Podsumowanie PV i RCE (eksport)
    radiations = [r[1] for r in weather_rows if r[1] is not None]
    clouds = [r[2] for r in weather_rows if r[2] is not None]
    max_rad = round(max(radiations), 1) if radiations else None
    avg_cloud = round(sum(clouds) / len(clouds), 1) if clouds else None
    peak_pv_hours = [
        {"hour_utc": r[0], "radiation_wm2": r[1], "cloud_pct": r[2], "temp_c": r[3]}
        for r in sorted(weather_rows, key=lambda x: x[1] or 0.0, reverse=True)[:3]
        if (r[1] or 0.0) >= 50.0
    ]

    cheapest_rce = [{"hour_local": r[0], "rce_pln_kwh": r[1]} for r in rce_rows[:3]]
    priciest_rce = [{"hour_local": r[0], "rce_pln_kwh": r[1]} for r in rce_rows[-3:][::-1]]

    pv_rce_plan = {
        "max_radiation_wm2": max_rad,
        "avg_cloud_cover_pct": avg_cloud,
        "peak_pv_hours_utc": peak_pv_hours,
        "cheapest_export_rce_hours_local": cheapest_rce,
        "highest_export_rce_hours_local": priciest_rce,
        "pv_strategy": (
            "Dzień z wyraźnym słońcem — priorytet ładowania baterii z PV w najtańszych godzinach RCE, "
            "eksport nadwyżek w najdroższych godzinach RCE."
            if (max_rad is not None and max_rad >= 150.0)
            else "Dzień niskiej produkcji PV (<150 W/m²) — skup się na arbitrażu G13, a niewielkie PV zużyj na bieżąco / doładowanie baterii."
        ),
    }

    return {
        "status": "ok",
        "plan_date": date_str,
        "season": season,
        "day_type": day_type,
        "billing_rules": {
            "import": "Tauron G13 (stałe strefy czasowe)",
            "export": "PSE RCE (godzinowe/15-min ceny rynkowe do depozytu prosumenckiego)",
        },
        "battery_g13_plan": battery_g13_plan,
        "pv_rce_plan": pv_rce_plan,
        "heat_pump_plan": heat_pump_plan,
    }


def get_inverter_schedule() -> dict[str, Any]:
    """Read and decode the current Solplanet ASW10kH-T3 battery mode and custom schedule (read-only)."""
    try:
        state = fetch_inverter_state()
    except Exception as err:
        return {"status": "error", "message": f"Failed to reach Solplanet inverter: {err}"}

    return {
        "status": "ok",
        "sn": state["sn"],
        "active_mod_r": state["mod_r"],
        "active_work_mode": state["work_mode"],
        "charge_max_soc": state["charge_max_soc"],
        "discharge_max_soc": state["discharge_max_soc"],
        "pin_w": state["pin_w"],
        "pout_w": state["pout_w"],
        "custom_schedule": state["custom_schedule"],
    }


def preview_solplanet_schedule(
    target_date: str | None = None,
    min_pv_radiation_wm2: float = 150.0,
) -> dict[str, Any]:
    """Dry-run: propose Solplanet Custom Mode (mod_r=4) discharge slots for target_date from PSE RCE + weather.

    Does NOT write anything to the inverter. Returns a diff (current vs proposed) and the exact
    setting.cgi payload that would be sent after user approval.

    Args:
        target_date: Date in YYYY-MM-DD format (defaults to tomorrow if PSE RCE exists, else today).
        min_pv_radiation_wm2: Minimum peak solar radiation [W/m²] to activate RCE PV-shifting slots.
    """
    try:
        inv_state = fetch_inverter_state()
    except Exception as err:
        return {"status": "error", "message": f"Failed to reach Solplanet inverter: {err}"}

    with sqlite3.connect(DB_PATH, timeout=10.0) as conn:
        if target_date:
            plan_date = date.fromisoformat(target_date)
        else:
            tomorrow = date.today() + timedelta(days=1)
            has_tomorrow = conn.execute(
                "SELECT 1 FROM pse_rce_prices WHERE business_date = ? LIMIT 1",
                (tomorrow.isoformat(),),
            ).fetchone()
            plan_date = tomorrow if has_tomorrow else date.today()

        date_str = plan_date.isoformat()
        max_rad_row = conn.execute(
            "SELECT max(shortwave_radiation_wm2) FROM weather_hourly WHERE substr(recorded_at, 1, 10) = ?",
            (date_str,),
        ).fetchone()
        max_rad = float(max_rad_row[0]) if max_rad_row and max_rad_row[0] is not None else 0.0

        rce_rows = conn.execute(
            """
            SELECT CAST(substr(local_period, 1, 2) AS INTEGER) AS hour_local,
                   round(avg(rce_pln_kwh), 4) AS avg_rce
            FROM pse_rce_prices
            WHERE business_date = ?
            GROUP BY hour_local
            ORDER BY hour_local
            """,
            (date_str,),
        ).fetchall()

    day_key = WEEKDAY_TO_SOLPLANET_KEY[plan_date.weekday()]
    current_slots = inv_state["custom_schedule"].get(day_key, [])

    if not rce_rows:
        return {"status": "error", "message": f"No PSE RCE prices in DB for {date_str}."}

    # Godziny dzienne PV (06:00-15:00): szukamy dołka RCE i blokujemy ładowanie (mode_code=3) przed dołkiem,
    # gdy cena RCE jest powyżej mediany godzin dziennych.
    daytime_rce = [(h, p) for h, p in rce_rows if 6 <= h <= 15]
    if max_rad < min_pv_radiation_wm2 or not daytime_rce:
        proposed_slots = []
        rationale = (
            f"Prognozowane maks. nasłonecznienie ({max_rad} W/m²) poniżej progu {min_pv_radiation_wm2} W/m² — "
            "brak potrzeby blokowania ładowania PV przed dołkiem RCE (zostaw pusty harmonogram lub tryb G13 TOU)."
        )
    else:
        trough_hour = min(daytime_rce, key=lambda x: x[1])[0]
        median_rce = statistics.median(p for _, p in daytime_rce)
        discharge_hours = [h for h, p in daytime_rce if h < trough_hour and p >= median_rce]
        proposed_slots = build_discharge_slots_for_hours(discharge_hours, mode_code=3)
        rationale = (
            f"Maks. nasłonecznienie {max_rad} W/m², dołek RCE w godzinie {trough_hour:02d}:00 "
            f"(mediana dzienna {median_rce:.4f} zł/kWh). Proponowane bloki Rozładowywanie (mode=3) "
            f"dla godzin {discharge_hours}, aby ładować baterię dopiero w dołku RCE."
        )

    proposed_define = dict(inv_state["raw_define"])
    proposed_define[day_key] = pack_day_slots(proposed_slots)

    return {
        "status": "ok",
        "dry_run": True,
        "plan_date": date_str,
        "solplanet_day_key": day_key,
        "active_work_mode": inv_state["work_mode"],
        "rationale": rationale,
        "diff": {
            "current_slots": current_slots,
            "proposed_slots": [s.to_dict() for s in proposed_slots],
        },
        "proposed_setting_cgi_payload": {
            "device": 4,
            "action": "setdefine",
            "value": {**proposed_define, "sn": inv_state["sn"]},
        },
    }

def apply_solplanet_schedule(
    tool_context: ToolContext,
    target_date: str | None = None,
    min_pv_radiation_wm2: float = 150.0,
) -> dict[str, Any]:
    """Apply proposed Solplanet Custom Mode schedule for target_date with mandatory Human-in-the-Loop approval.

    Args:
        target_date: Date in YYYY-MM-DD format (defaults to tomorrow if PSE RCE exists, else today).
        min_pv_radiation_wm2: Minimum peak solar radiation [W/m²] to activate RCE PV-shifting slots.
    """
    preview = preview_solplanet_schedule(
        target_date=target_date,
        min_pv_radiation_wm2=min_pv_radiation_wm2,
    )
    if preview.get("status") != "ok":
        return preview

    confirmation = tool_context.tool_confirmation
    if confirmation is None:
        tool_context.request_confirmation(
            hint=(
                f"Zatwierdź zapis harmonogramu Solplanet (Tryb niestandardowy) na "
                f"{preview['plan_date']} ({preview['solplanet_day_key']}): "
                f"{preview['diff']['current_slots']} -> {preview['diff']['proposed_slots']}"
            ),
            payload=preview["proposed_setting_cgi_payload"],
        )
        tool_context.actions.skip_summarization = True
        return {
            "status": "pending_confirmation",
            "message": "Awaiting explicit user approval before writing to Solplanet inverter.",
            "diff": preview["diff"],
        }

    if not confirmation.confirmed:
        return {
            "status": "rejected",
            "message": "User rejected the inverter schedule update. No changes were written.",
        }

    try:
        result = push_inverter_define(preview["proposed_setting_cgi_payload"])
    except Exception as err:
        return {"status": "error", "message": f"Failed to write Solplanet schedule: {err}"}

    tool_context.state["last_solplanet_write_ts"] = time.time()
    return {
        "status": "applied",
        "plan_date": preview["plan_date"],
        "solplanet_day_key": preview["solplanet_day_key"],
        "diff": preview["diff"],
        "inverter_response": result,
    }