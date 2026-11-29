from types import SimpleNamespace

import pytest

from home_ops_analyst.callbacks import sql_safety_guardrail


def _make_tool(name: str = "run_sql_query") -> SimpleNamespace:
    return SimpleNamespace(name=name)


def _make_ctx() -> SimpleNamespace:
    return SimpleNamespace(state={})


@pytest.mark.parametrize(
    "query",
    [
        "SELECT grid_power_w FROM solar_metrics",
        "SELECT count(*) FROM solar_metrics;",
        "WITH recent AS (SELECT * FROM solar_metrics LIMIT 10) SELECT * FROM recent",
    ],
)
def test_allows_safe_select_queries(query: str) -> None:
    ctx = _make_ctx()
    result = sql_safety_guardrail(_make_tool(), {"query": query}, ctx)  # type: ignore[arg-type]
    assert result is None
    assert "blocked_sql_attempts" not in ctx.state


@pytest.mark.parametrize(
    "query",
    [
        "DELETE FROM solar_metrics WHERE id = 1",
        "DROP TABLE solar_metrics",
        "UPDATE solar_metrics SET grid_power_w = 0",
        "SELECT count(*) FROM solar_metrics; DROP TABLE solar_metrics;",
        "PRAGMA table_info(solar_metrics)",
    ],
)
def test_blocks_mutating_or_unsafe_queries(query: str) -> None:
    ctx = _make_ctx()
    result = sql_safety_guardrail(_make_tool(), {"query": query}, ctx)  # type: ignore[arg-type]
    assert result is not None
    assert result["status"] == "blocked"
    assert ctx.state["blocked_sql_attempts"] == 1


def test_ignores_other_tools() -> None:
    ctx = _make_ctx()
    result = sql_safety_guardrail(_make_tool("get_database_schema"), {}, ctx)  # type: ignore[arg-type]
    assert result is None