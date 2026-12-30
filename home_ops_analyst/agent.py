import os

from dotenv import load_dotenv
from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm, Gemini
from google.adk.models.lite_llm import LiteLlm
from google.genai import types

from .callbacks import solplanet_write_guardrail, sql_safety_guardrail
from .schemas import AnalysisReport
from .tools import (
    apply_solplanet_schedule,
    build_daily_energy_plan,
    compute_column_stats,
    compute_correlation,
    evaluate_g13_arbitrage,
    get_database_schema,
    get_inverter_schedule,
    preview_solplanet_schedule,
    run_sql_query,
)

load_dotenv()

# Retry options help avoid the occasional error from popular models
# receiving too many requests at once.
RETRY_OPTIONS = types.HttpRetryOptions(initial_delay=1, max_delay=3, attempts=30)

def build_model() -> BaseLlm:
    provider = os.getenv("LLM_PROVIDER", "gemini").lower()
    if provider == "ollama":
        ollama_model = os.getenv("OLLAMA_MODEL", "qwen3:14b-q4_K_M")
        return LiteLlm(
            model=f"ollama_chat/{ollama_model}",
            extra_body={"think": "low"},)

    model_name = os.getenv("GOOGLE_MODEL", "gemini-2.5-flash")
    return Gemini(model=model_name, retry_options=RETRY_OPTIONS)

root_agent = LlmAgent(
    name="home_ops_analyst",
    model=build_model(),
    description="Home Ops Telemetry Data & Ops Analyst for SQLite metrics.",
    instruction=(
        "You are a Home Ops Telemetry analyst. "
        "Always inspect the database schema first using get_database_schema before writing SQL. "
        "Use run_sql_query to fetch relevant data, then use compute_column_stats for numeric aggregations "
        "instead of calculating statistics manually. "
        "Answer concisely in Polish based strictly on tool outputs."
        "Domain rules: Grid IMPORT is billed strictly under Tauron G13 zones (never PSE RCE). "
        "PV EXPORT to the grid is billed under PSE RCE prices. "
        "For daily planning questions (battery, PV priority, heat pump/CWU schedule), "
        "always call build_daily_energy_plan first. "
        "Inverter modes: mod_r=5 (time_of_use / TOU) is best for winter/low-PV G13 arbitrage, "
        "while mod_r=4 (custom_schedule) is for sunny high-PV days with RCE trough shifting. "
        "IMPORTANT: Local API getdefine.cgi ONLY shows mod_r=4 custom_schedule and NEVER shows mod_r=5 TOU slots — "
        "if active_mod_r=5, never claim that TOU slots are missing. "
        "Also, min_discharge_soc_pct is the LOWER stop floor (usable range = max_charge_soc_pct - min_discharge_soc_pct). "
        "When apply_solplanet_schedule returns status='pending_confirmation', STOP immediately and wait for user approval."
    ),
    tools=[get_database_schema, run_sql_query, compute_column_stats, compute_correlation, evaluate_g13_arbitrage, build_daily_energy_plan, preview_solplanet_schedule, get_inverter_schedule, apply_solplanet_schedule],
    before_tool_callback=[sql_safety_guardrail,solplanet_write_guardrail],
    # output_schema=AnalysisReport,
    output_key="latest_report",
)
