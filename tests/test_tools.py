import sqlite3
from pathlib import Path

import pytest

from home_ops_analyst import tools


def _seed_test_db(db_path: Path) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE weather_hourly (
                recorded_at TEXT PRIMARY KEY,
                temperature_c REAL,
                cloud_cover_pct REAL,
                shortwave_radiation_wm2 REAL,
                direct_radiation_wm2 REAL,
                is_forecast INTEGER NOT NULL
            );
            CREATE TABLE pse_rce_prices (
                recorded_at_utc TEXT PRIMARY KEY,
                business_date TEXT NOT NULL,
                local_period TEXT NOT NULL,
                rce_pln_mwh REAL NOT NULL,
                rce_pln_kwh REAL NOT NULL
            );
            INSERT INTO weather_hourly VALUES
                ('2026-12-06T11:00:00+00:00', 2.0, 80.0, 220.0, 100.0, 1),
                ('2026-12-07T11:00:00+00:00', 1.0, 100.0, 40.0, 5.0, 1);
            INSERT INTO pse_rce_prices VALUES
                ('2026-12-06T00:00:00+00:00', '2026-12-06', '01:00 - 01:15', 700.0, 0.70),
                ('2026-12-06T16:00:00+00:00', '2026-12-06', '17:00 - 17:15', 1400.0, 1.40),
                ('2026-12-07T00:00:00+00:00', '2026-12-07', '01:00 - 01:15', 650.0, 0.65),
                ('2026-12-07T16:00:00+00:00', '2026-12-07', '17:00 - 17:15', 1500.0, 1.50);
            """
        )


def test_evaluate_g13_arbitrage_accounts_for_battery_degradation() -> None:
    res = tools.evaluate_g13_arbitrage()
    assert res["status"] == "ok"
    # Afternoon peak (+0.785 gross - 0.33 degradation = +0.455) is profitable
    assert res["profitable_for_afternoon_peak"] is True
    assert res["afternoon_peak_gross_margin_pln_kwh"] > 0.7
    assert res["afternoon_peak_net_after_degradation_pln_kwh"] > 0.4
    # Morning peak (+0.194 gross - 0.33 degradation = -0.136) is NOT profitable after wear
    assert res["profitable_for_morning_peak"] is False
    assert res["morning_peak_net_after_degradation_pln_kwh"] < 0


def test_build_daily_energy_plan_weekend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "test.db"
    _seed_test_db(db_path)
    monkeypatch.setattr(tools, "DB_PATH", db_path)

    plan = tools.build_daily_energy_plan(target_date="2026-12-06")
    assert plan["status"] == "ok"
    assert plan["day_type"] == "weekend"
    assert plan["season"] == "winter"
    assert plan["battery_g13_plan"]["grid_arbitrage_recommended"] is False
    assert plan["battery_g13_plan"]["backup_soc_floor_pct"] == 45
    assert plan["recommended_inverter_mode"]["mod_r"] == 5
    assert plan["pv_rce_plan"]["max_radiation_wm2"] == 220.0


def test_build_daily_energy_plan_workday_single_afternoon_cycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "test.db"
    _seed_test_db(db_path)
    monkeypatch.setattr(tools, "DB_PATH", db_path)

    plan = tools.build_daily_energy_plan(target_date="2026-12-07")
    assert plan["status"] == "ok"
    assert plan["day_type"] == "workday"
    g13 = plan["battery_g13_plan"]
    assert g13["grid_arbitrage_recommended"] is True
    assert g13["backup_soc_floor_pct"] == 45
    assert g13["charge_from_grid_windows_local"] == ["13:05-15:55"]
    assert g13["discharge_priority_windows_local"] == ["16:00-21:00"]
    assert plan["recommended_inverter_mode"]["mod_r"] == 5


@pytest.mark.parametrize("alias", ["today", "TODAY", "dzisiaj", "tomorrow", "jutro"])
def test_build_daily_energy_plan_accepts_date_aliases(
    alias: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "test.db"
    _seed_test_db(db_path)
    monkeypatch.setattr(tools, "DB_PATH", db_path)

    plan = tools.build_daily_energy_plan(target_date=alias)
    assert plan["status"] == "ok"
    assert len(plan["plan_date"]) == 10


def test_build_daily_energy_plan_invalid_date_returns_error_not_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "test.db"
    _seed_test_db(db_path)
    monkeypatch.setattr(tools, "DB_PATH", db_path)

    plan = tools.build_daily_energy_plan(target_date="next-friday")
    assert plan["status"] == "error"
    assert "Invalid target_date" in plan["message"]