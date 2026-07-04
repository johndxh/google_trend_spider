import pytest
from sqlalchemy import JSON
from sqlalchemy.dialects import mysql

from google_trend_spider.config import load_settings
from google_trend_spider.database import TrendDatabase


class _AwaitableResult:
    def __init__(self, result):
        self.result = result

    def __await__(self):
        async def _await_result():
            return self.result

        return _await_result().__await__()


class FakeIdentifierPreparer:
    def quote(self, value: str) -> str:
        return value


class FakeConnection:
    def __init__(self) -> None:
        self.executed_statements: list[str] = []
        self.dialect = mysql.dialect()

    def execute(self, statement):
        self.executed_statements.append(str(statement))
        return _AwaitableResult(None)

    async def run_sync(self, fn):
        return fn(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeAsyncEngine:
    def __init__(self, url: str, **kwargs) -> None:
        self.url = url
        self.kwargs = kwargs
        self.connection = FakeConnection()

    def begin(self):
        return self.connection

    async def dispose(self) -> None:
        return None


def test_database_tables_store_parsed_rows_without_json_columns():
    settings = load_settings("config/config.yaml")
    database = TrendDatabase(settings)

    query_columns = set(database.query_table.c.keys())
    point_columns = set(database.point_table.c.keys())

    assert "raw_payload" not in query_columns
    assert "query_payload" not in query_columns
    assert "values_payload" not in point_columns
    assert "formatted_values_payload" not in point_columns
    assert {"timestamp", "date_label", "keyword", "value", "formatted_value"}.issubset(
        point_columns
    )
    assert {"country", "country_name_en", "country_name_zh"}.issubset(query_columns)
    assert {"country", "country_name_en", "country_name_zh"}.issubset(point_columns)
    assert all(not isinstance(column.type, JSON) for column in database.query_table.c)
    assert all(not isinstance(column.type, JSON) for column in database.point_table.c)


def test_database_resolves_country_names_from_mapping_file():
    settings = load_settings("config/config.yaml")
    database = TrendDatabase(settings)

    assert database._resolve_country_code("JP") == "JP"
    assert database._resolve_country_name_en("JP") == "Japan"
    assert database._resolve_country_name_zh("JP") == "日本"
    assert database._resolve_country_name_en("US") == "United States"
    assert database._resolve_country_name_zh("US") == "美国"


@pytest.mark.asyncio
async def test_database_initialization_creates_missing_database(monkeypatch):
    settings = load_settings("config/config.yaml")
    database = TrendDatabase(settings)
    created_engines: list[FakeAsyncEngine] = []

    def fake_create_async_engine(url: str, **kwargs):
        engine = FakeAsyncEngine(url, **kwargs)
        created_engines.append(engine)
        return engine

    monkeypatch.setattr("google_trend_spider.database.create_async_engine", fake_create_async_engine)

    await database._ensure_database_exists()

    assert len(created_engines) == 1
    assert any(
        "CREATE DATABASE IF NOT EXISTS google_trend_spider" in statement
        for statement in created_engines[0].connection.executed_statements
    )


@pytest.mark.asyncio
async def test_database_adds_missing_columns_to_existing_tables(monkeypatch):
    settings = load_settings("config/config.yaml")
    database = TrendDatabase(settings)
    engine = FakeAsyncEngine("mysql+aiomysql://root:pass@localhost/test")
    database.engine = engine

    class FakeInspector:
        def __init__(self, columns: set[str]):
            self.columns = columns

        def has_table(self, table_name: str) -> bool:
            return True

        def get_columns(self, table_name: str):
            return [{"name": name} for name in self.columns]

    monkeypatch.setattr(
        "google_trend_spider.database.inspect",
        lambda engine: FakeInspector({"query_hash", "status"}),
    )

    await database._ensure_table_schema()

    assert any(
        "ALTER TABLE trend_queries ADD COLUMN country_name_en" in statement
        for statement in engine.connection.executed_statements
    )
    assert any(
        "ALTER TABLE trend_queries ADD COLUMN country_name_zh" in statement
        for statement in engine.connection.executed_statements
    )
