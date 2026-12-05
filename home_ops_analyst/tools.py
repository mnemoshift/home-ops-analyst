import os
import sqlite3
import statistics
from pathlib import Path
from typing import Any

from google.adk.tools import ToolContext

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
        "sample_rows": rows[:3],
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