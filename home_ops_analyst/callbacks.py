import os
import re
import time
from typing import Any

from google.adk.tools import ToolContext
from google.adk.tools.base_tool import BaseTool

FORBIDDEN_SQL_PATTERN = re.compile(
    r"\b(DROP|DELETE|UPDATE|INSERT|ALTER|REPLACE|TRUNCATE|CREATE|ATTACH|DETACH|PRAGMA|VACUUM)\b",
    re.IGNORECASE,
)


def sql_safety_guardrail(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
) -> dict[str, Any] | None:
    """Deterministically block any non-SELECT or mutating SQL before run_sql_query executes."""
    if tool.name != "run_sql_query":
        return None

    raw_query = str(args.get("query", "")).strip()
    if not raw_query:
        return {"status": "blocked", "reason": "Empty SQL query is not allowed."}

    # Usuń pojedynczy końcowy średnik, ale zablokuj wielokrotne instrukcje (np. SELECT 1; DROP TABLE ...)
    normalized = raw_query.rstrip(";").strip()
    if ";" in normalized:
        return _block(tool_context, "Multiple SQL statements are not allowed.")

    if not normalized.upper().startswith(("SELECT", "WITH")):
        return _block(tool_context, "Only SELECT (or WITH ... SELECT) queries are permitted.")

    if match := FORBIDDEN_SQL_PATTERN.search(normalized):
        return _block(
            tool_context,
            f"Forbidden SQL keyword detected: {match.group(1).upper()}.",
        )

    return None


def _block(tool_context: ToolContext, reason: str) -> dict[str, Any]:
    blocked_count = int(tool_context.state.get("blocked_sql_attempts", 0)) + 1
    tool_context.state["blocked_sql_attempts"] = blocked_count
    return {
        "status": "blocked",
        "reason": reason,
        "blocked_attempts_in_session": blocked_count,
    }

EEPROM_COOLDOWN_SECONDS = 3600  # maks. 1 zapis na godzinę (ochrona EEPROM falownika)


def solplanet_write_guardrail(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
) -> dict[str, Any] | None:
    """Enforce kill-switch and EEPROM cooldown before any write to Solplanet."""
    if tool.name != "apply_solplanet_schedule":
        return None

    # Pozwól przejść 1. fazie HITL (request_confirmation), żebyś mógł przetestować dialog w UI;
    # twardą blokadę egzekwujemy przed faktycznym zapisem (po potwierdzeniu).
    confirmation = tool_context.tool_confirmation
    if confirmation is None or not confirmation.confirmed:
        return None

    if os.getenv("SOLPLANET_WRITE_ENABLED", "false").lower() != "true":
        return {
            "status": "blocked",
            "reason": "Write blocked by kill-switch: set SOLPLANET_WRITE_ENABLED=true in .env to allow inverter writes.",
        }

    last_ts = float(tool_context.state.get("last_solplanet_write_ts", 0.0))
    elapsed = time.time() - last_ts
    if last_ts > 0 and elapsed < EEPROM_COOLDOWN_SECONDS:
        remaining_min = int((EEPROM_COOLDOWN_SECONDS - elapsed) // 60) + 1
        return {
            "status": "blocked",
            "reason": f"EEPROM protection cooldown active. Wait ~{remaining_min} min before next write.",
        }

    return None