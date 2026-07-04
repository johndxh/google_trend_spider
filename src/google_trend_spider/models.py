from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator


class TrendQuery(BaseModel):
    country: str = Field(min_length=0, max_length=16)
    keywords: list[str] = Field(min_length=1)
    start_date: date
    end_date: date
    category: int | None = None
    property: str | None = None

    @field_validator("keywords")
    @classmethod
    def strip_keywords(cls, keywords: list[str]) -> list[str]:
        return [keyword.strip() for keyword in keywords if keyword.strip()]

    @field_validator("end_date")
    @classmethod
    def validate_date_range(cls, end_date: date, info: Any) -> date:
        start_date = info.data.get("start_date")
        if start_date and end_date <= start_date:
            raise ValueError("end_date must be later than start_date")
        return end_date


class DateRange(BaseModel):
    start_date: date
    end_date: date

    @field_validator("end_date")
    @classmethod
    def validate_date_range(cls, end_date: date, info: Any) -> date:
        start_date = info.data.get("start_date")
        if start_date and end_date <= start_date:
            raise ValueError("end_date must be later than start_date")
        return end_date


class BatchTrendRequest(BaseModel):
    countries: list[str] = Field(min_length=1)
    keywords: list[str] = Field(min_length=1)
    date_ranges: list[DateRange] = Field(min_length=1)
    category: int | None = None
    property: str | None = None
    keyword_group_size: int | None = None
    include_raw: bool = False

    @field_validator("countries")
    @classmethod
    def normalize_countries(cls, countries: list[str]) -> list[str]:
        return [country.strip().upper() for country in countries if country.strip()]

    @field_validator("keywords")
    @classmethod
    def normalize_keywords(cls, keywords: list[str]) -> list[str]:
        return [keyword.strip() for keyword in keywords if keyword.strip()]


class TrendPoint(BaseModel):
    date: str
    timestamp: int | None = None
    source_time: str | None = None
    values: dict[str, int]
    formatted_values: dict[str, str] = Field(default_factory=dict)
    is_partial: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def normalize_timestamp_to_source_time(cls, values: Any) -> Any:
        if not isinstance(values, dict):
            return values

        normalized_values = dict(values)
        timestamp = normalized_values.get("timestamp")
        source_time = normalized_values.get("source_time")
        if source_time is None and timestamp not in {None, ""}:
            try:
                timestamp_value = int(timestamp)
                normalized_values["source_time"] = datetime.fromtimestamp(
                    timestamp_value, tz=timezone.utc
                ).strftime("%Y-%m-%d %H:%M:%S")
            except (TypeError, ValueError, OverflowError):
                normalized_values["source_time"] = None
        return normalized_values


class TrendResult(BaseModel):
    query: TrendQuery
    points: list[TrendPoint]
    raw: dict[str, Any] | None = None


class CacheState:
    success_with_data = "success_with_data"
    success_empty = "success_empty"
    failed = "failed"


class WidgetResult(BaseModel):
    query: TrendQuery
    widgets: list[dict[str, Any]]


class BatchTaskResult(BaseModel):
    task_id: str
    query_hash: str
    status: str
    attempts: int
    query: TrendQuery
    point_count: int = 0
    error: str | None = None
    result: TrendResult | None = None


class BatchTrendResponse(BaseModel):
    total: int
    succeeded: int
    failed: int
    results: list[BatchTaskResult]


class CountryOption(BaseModel):
    code: str
    name: str
