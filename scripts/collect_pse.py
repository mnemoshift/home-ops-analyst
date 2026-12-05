import argparse
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel

PSE_RCE_URL = "https://api.raporty.pse.pl/api/rce-pln"
DEFAULT_DB_PATH = Path("data/home_ops.db")


class PseRceItem(BaseModel):
    dtime_utc: str
    business_date: str
    period: str
    rce_pln: float


class PseRceResponse(BaseModel):
    value: list[PseRceItem]
    nextLink: str | None = None


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS pse_rce_prices (
    recorded_at_utc TEXT PRIMARY KEY,
    business_date TEXT NOT NULL,
    local_period TEXT NOT NULL,
    rce_pln_mwh REAL NOT NULL,
    rce_pln_kwh REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pse_rce_business_date
    ON pse_rce_prices (business_date);
"""

UPSERT_SQL = """
INSERT INTO pse_rce_prices (
    recorded_at_utc,
    business_date,
    local_period,
    rce_pln_mwh,
    rce_pln_kwh
) VALUES (?, ?, ?, ?, ?)
ON CONFLICT(recorded_at_utc) DO UPDATE SET
    business_date = excluded.business_date,
    local_period = excluded.local_period,
    rce_pln_mwh = excluded.rce_pln_mwh,
    rce_pln_kwh = excluded.rce_pln_kwh;
"""


def fetch_rce_since(start_date: date) -> list[PseRceItem]:
    items: list[PseRceItem] = []
    url: str | None = PSE_RCE_URL
    params: dict[str, str] | None = {
        "$filter": f"business_date ge '{start_date.isoformat()}'",
        "$first": "500",
    }

    with httpx.Client(timeout=15.0) as client:
        while url:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            parsed = PseRceResponse.model_validate(resp.json())
            items.extend(parsed.value)
            url = parsed.nextLink
            params = None  # nextLink zawiera już pełne query params

    return items


def save_rce(conn: sqlite3.Connection, items: list[PseRceItem]) -> int:
    rows = []
    for item in items:
        dt_utc = datetime.fromisoformat(item.dtime_utc).replace(tzinfo=timezone.utc)
        rows.append(
            (
                dt_utc.isoformat(timespec="seconds"),
                item.business_date,
                item.period,
                item.rce_pln,
                round(item.rce_pln / 1000.0, 5),
            )
        )
    conn.executemany(UPSERT_SQL, rows)
    conn.commit()
    return len(rows)


def main() -> None:
    load_dotenv()
    default_db = Path(os.getenv("DB_PATH", str(DEFAULT_DB_PATH)))

    parser = argparse.ArgumentParser(description="Collect PSE RCE-PLN 15-min prices to SQLite.")
    parser.add_argument("--db", type=Path, default=default_db)
    parser.add_argument("--days-back", type=int, default=2, help="How many past days to fetch")
    args = parser.parse_args()

    start_date = date.today() - timedelta(days=args.days_back)
    items = fetch_rce_since(start_date)

    args.db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.db, timeout=10.0) as conn:
        conn.executescript(CREATE_TABLE_SQL)
        count = save_rce(conn, items)

    print(f"Upserted {count} PSE RCE rows into {args.db} (since {start_date.isoformat()})")


if __name__ == "__main__":
    main()