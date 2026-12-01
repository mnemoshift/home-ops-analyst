from typing import Literal

from pydantic import BaseModel, Field


class MetricSummary(BaseModel):
    metric_name: str = Field(description="Column name, e.g. grid_power_w")
    unit: str = Field(description="Measurement unit, e.g. W, V, %, C")
    count: int = Field(description="Number of samples")
    min_value: float
    max_value: float
    mean_value: float
    median_value: float
    stdev_value: float

class AnalysisReport(BaseModel):
    status: Literal["ok", "blocked", "error"] = Field(
        description="Overall execution status of the user request"
    )
    summary_pl: str = Field(
        description="Concise analytical summary in Polish based strictly on tool outputs"
    )
    sql_executed: str | None = Field(
        default=None,
        description="The SQL SELECT query executed, if any",
    )
    metrics: list[MetricSummary] = Field(
        default_factory=list,
        description="Computed numeric statistics for requested metrics",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Any anomalies, missing data, or blocked query notices",
    )    