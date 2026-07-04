from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class ServerConfig(BaseModel):
    host: str
    port: int
    reload: bool


class GoogleRequestConfig(BaseModel):
    method: str
    timeout_seconds: float
    max_retries: int
    retry_backoff_seconds: float
    trim_prefixes: list[str]
    resolution: str = "MONTH"
    params: dict[str, Any]
    warmup_params: dict[str, Any]
    headers: dict[str, str]


class GoogleCookieConfig(BaseModel):
    enabled: bool
    raw_cookie: str
    values: dict[str, str]
    domain: str
    path: str
    clear_session_on_refresh: bool
    refresh_before_each_request: bool
    refresh_on_status_codes: list[int]
    refresh_on_html_response: bool
    max_refreshes_per_request: int = Field(ge=0)


class GoogleTrendsConfig(BaseModel):
    base_url: str
    explore_path: str
    warmup_path: str
    geo_picker_path: str
    widget_paths: dict[str, str]
    widget_ids: dict[str, str]
    request: GoogleRequestConfig
    cookies: GoogleCookieConfig


class QueryConfig(BaseModel):
    default_category: int
    default_property: str
    default_comparison_item_type: str
    accepted_time_format: str
    time_range_template: str


class InputFilesConfig(BaseModel):
    directory: str
    keywords_file: str
    countries_file: str
    dates_file: str
    available_countries_file: str
    comment_prefix: str
    date_range_separator: str
    country_output_separator: str
    include_worldwide: bool
    worldwide_code: str
    worldwide_name: str


class StorageConfig(BaseModel):
    output_dir: str
    output_extension: str
    write_pretty_json: bool
    cache: CacheConfig
    database: DatabaseConfig


class CacheConfig(BaseModel):
    enabled: bool
    url: str
    encoding: str
    decode_responses: bool
    result_key_prefix: str
    state_key_prefix: str
    lock_key_prefix: str
    result_ttl_seconds: int
    lock_ttl_seconds: int
    duplicate_wait_seconds: float
    duplicate_wait_attempts: int


class DatabaseConfig(BaseModel):
    enabled: bool
    url: str
    echo: bool
    pool_pre_ping: bool
    create_tables_on_startup: bool
    query_table: str
    point_table: str
    query_hash_algorithm: str


class ApiRoutesConfig(BaseModel):
    health: str
    interest_over_time: str
    batch_interest_over_time: str
    discover_countries: str
    raw_widgets: str


class ApiConfig(BaseModel):
    routes: ApiRoutesConfig


class CrawlerStatusesConfig(BaseModel):
    queued: str
    running: str
    retrying: str
    succeeded: str
    failed: str


class CrawlerConfig(BaseModel):
    queue_max_size: int = Field(gt=0)
    worker_count: int = Field(gt=0)
    max_requeue_attempts: int = Field(ge=0)
    requeue_backoff_seconds: float = Field(ge=0)
    keyword_group_size: int = Field(gt=0)
    statuses: CrawlerStatusesConfig


class AppInfoConfig(BaseModel):
    name: str
    version: str = Field(coerce_numbers_to_str=True)


class Settings(BaseModel):
    app: AppInfoConfig
    server: ServerConfig
    google_trends: GoogleTrendsConfig
    query: QueryConfig
    input_files: InputFilesConfig
    storage: StorageConfig
    crawler: CrawlerConfig
    api: ApiConfig


def load_settings(config_path: str | Path) -> Settings:
    path = Path(config_path)
    with path.open("r", encoding="utf-8") as file:
        raw_config = yaml.safe_load(file)
    return Settings.model_validate(raw_config)
