import os

from dotenv import load_dotenv
from google.adk.agents import LlmAgent
from google.adk.models import Gemini
from google.genai import types

from .callbacks import sql_safety_guardrail
from .tools import compute_column_stats, get_database_schema, run_sql_query

load_dotenv()
model_name = os.getenv("GOOGLE_MODEL_NAME")

# Retry options help avoid the occasional error from popular models
# receiving too many requests at once.
RETRY_OPTIONS = types.HttpRetryOptions(initial_delay=1, max_delay=3, attempts=30)

root_agent = LlmAgent(
    name="home_ops_analyst",
    model=Gemini(model=model_name, retry_options=RETRY_OPTIONS),
    description="Home Ops Telemetry Data & Ops Analyst for SQLite metrics.",
    instruction=(
        "You are a Home Ops Telemetry analyst. "
        "Always inspect the database schema first using get_database_schema before writing SQL. "
        "Use run_sql_query to fetch relevant data, then use compute_column_stats for numeric aggregations "
        "instead of calculating statistics manually. "
        "Answer concisely in Polish based strictly on tool outputs."
    ),
    tools=[get_database_schema, run_sql_query, compute_column_stats],
    before_tool_callback=sql_safety_guardrail,
)


