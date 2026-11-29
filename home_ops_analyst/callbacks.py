import re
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