from datetime import date
from unittest.mock import patch

import pytest

from google_trend_spider.config import load_settings
from google_trend_spider.models import TrendPoint, TrendQuery, TrendResult
from google_trend_spider.service import TrendSpiderService


class FakeCache:
    def __init__(self, result: TrendResult | None = None):
        self.result = result
        self.saved: TrendResult | None = None

    async def get_result(self, _: str) -> TrendResult | None:
        return self.result

    async def set_result(self, _: str, result: TrendResult) -> None:
        self.saved = result

    async def acquire_lock(self, _: str) -> bool:
        return True

    async def release_lock(self, _: str) -> None:
        return None

    async def mark_failed(self, _: str) -> None:
        return None


class FakeDatabase:
    def __init__(self, result: TrendResult | None = None):
        self.result = result
        self.saved: TrendResult | None = None

    async def get_result(self, _: str, __: TrendQuery) -> TrendResult | None:
        return self.result

    async def save_result(self, _: str, result: TrendResult) -> None:
        self.saved = result

    async def save_failure(self, _: str, __: TrendQuery, error_message: str) -> None:
        self.saved_error = error_message


class FakeGoogleClient:
    def __init__(self):
        self.called = False

    async def interest_over_time(
        self, query: TrendQuery, include_raw: bool = False
    ) -> TrendResult:
        self.called = True
        return build_result(query)


def build_query() -> TrendQuery:
    return TrendQuery(
        country="JP",
        keywords=["happiness"],
        start_date=date.fromisoformat("2020-01-01"),
        end_date=date.fromisoformat("2026-01-01"),
    )


def build_result(query: TrendQuery) -> TrendResult:
    return TrendResult(
        query=query,
        points=[
            TrendPoint(
                date="1月 2020",
                timestamp=1577836800,
                source_time="2020-01-01 00:00:00",
                values={"happiness": 80},
            )
        ],
        raw={"default": {"timelineData": []}},
    )


@pytest.mark.asyncio
async def test_service_uses_cache_before_google():
    settings = load_settings("config/config.yaml")
    query = build_query()
    cached_result = build_result(query)
    service = TrendSpiderService(settings)
    fake_client = FakeGoogleClient()
    service.cache = FakeCache(cached_result)
    service.database = FakeDatabase()
    service.client = fake_client

    result = await service.fetch_interest_over_time(query)

    assert result.points == cached_result.points
    assert result.raw is None
    assert fake_client.called is False


@pytest.mark.asyncio
async def test_service_logs_success_and_failure_for_requests():
    settings = load_settings("config/config.yaml")
    query = build_query()
    service = TrendSpiderService(settings)
    service.cache = FakeCache()
    service.database = FakeDatabase()
    service.client = FakeGoogleClient()

    with patch("google_trend_spider.service.logger.success") as success_mock, patch(
        "google_trend_spider.service.logger.exception"
    ) as exception_mock:
        await service.fetch_interest_over_time(query)

    success_mock.assert_called_once()
    exception_mock.assert_not_called()

    service.client = FakeGoogleClient()
    service.client.interest_over_time = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom"))

    with patch("google_trend_spider.service.logger.success") as success_mock, patch(
        "google_trend_spider.service.logger.exception"
    ) as exception_mock:
        with pytest.raises(RuntimeError):
            await service.fetch_interest_over_time(query)

    exception_mock.assert_called_once()


@pytest.mark.asyncio
async def test_service_persists_cache_hits_to_database():
    settings = load_settings("config/config.yaml")
    query = build_query()
    cached_result = build_result(query)
    service = TrendSpiderService(settings)
    service.cache = FakeCache(cached_result)
    service.database = FakeDatabase()
    service.client = FakeGoogleClient()

    result = await service.fetch_interest_over_time(query, include_raw=True)

    assert result == cached_result
    assert isinstance(service.database.saved, TrendResult)
    assert service.database.saved.points[0].source_time == "2020-01-01 00:00:00"


@pytest.mark.asyncio
async def test_service_uses_database_before_google_and_backfills_cache():
    settings = load_settings("config/config.yaml")
    query = build_query()
    stored_result = build_result(query)
    service = TrendSpiderService(settings)
    fake_cache = FakeCache()
    fake_client = FakeGoogleClient()
    service.cache = fake_cache
    service.database = FakeDatabase(stored_result)
    service.client = fake_client

    result = await service.fetch_interest_over_time(query, include_raw=True)

    assert result == stored_result
    assert fake_cache.saved == stored_result
    assert fake_client.called is False
