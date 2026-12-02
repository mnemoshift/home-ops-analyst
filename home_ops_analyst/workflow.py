import os

from dotenv import load_dotenv
from google.adk import Workflow
from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm, Gemini
from google.adk.models.lite_llm import LiteLlm
from google.adk.workflow import START
from google.genai import types

from .callbacks import sql_safety_guardrail
from .schemas import AnalysisReport
from .tools import compute_column_stats, get_database_schema, run_sql_query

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

sql_analyst = LlmAgent(
    name="sql_analyst",
    model=build_model(),
    description="Inspects SQLite schema, runs safe SELECT queries, and computes statistics.",
    instruction=(
        "You are a Home Ops Telemetry analyst. "
        "Always inspect the database schema first using get_database_schema before writing SQL. "
        "Use run_sql_query to fetch relevant data, then use compute_column_stats for numeric aggregations "
        "instead of calculating statistics manually. "
        "Provide all exact computed numbers, the executed SQL query, and any warnings or blocked attempts."
    ),
    tools=[get_database_schema, run_sql_query, compute_column_stats],
    output_key="raw_analysis",
    before_tool_callback=sql_safety_guardrail,
)

report_formatter = LlmAgent(
    name="report_formatter",
    model=build_model(),
    description="Formats raw telemetry analysis into a strict Pydantic AnalysisReport JSON.",
    instruction=(
        "Convert the following raw analysis into a strict JSON matching the AnalysisReport schema. "
        "Write summary_pl in concise Polish. Do not invent any numbers.\n\n"
        "Raw analysis:\n{raw_analysis}"
    ),
    output_schema=AnalysisReport,
    output_key="latest_report",
)

root_agent_workflow = Workflow(
    name="home_ops_analyst",
    description="Home Ops Telemetry Data & Ops Analyst pipeline (SQL analysis -> JSON report).",
    edges=[
        (START, sql_analyst, report_formatter),
    ]
)
