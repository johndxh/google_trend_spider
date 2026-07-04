import asyncio
from datetime import date

import pytest

from google_trend_spider.config import load_settings
from google_trend_spider.crawler import BatchCrawler
from google_trend_spider.models import BatchTrendRequest, DateRange, TrendPoint, TrendResult


class FakeBatchService:
    def __init__(self, failures_before_success: int = 0):
        self.calls = 0
        self.failures_before_success = failures_before_success

    async def fetch_interest_over_time(self, query, include_raw: bool = False):
        self.calls += 1
        if self.calls <= self.failures_before_success:
            raise RuntimeError("temporary failure")
        return TrendResult(
            query=query,
            points=[
                TrendPoint(
                    date="1月 2020",
                    timestamp=1577836800,
                    values={query.keywords[0]: 80},
                )
            ],
            raw={"ok": True} if include_raw else None,
        )


def build_request() -> BatchTrendRequest:
    return BatchTrendRequest(
        countries=["JP", "US"],
        keywords=["happiness", "joy"],
        date_ranges=[
            DateRange(
                start_date=date.fromisoformat("2020-01-01"),
                end_date=date.fromisoformat("2021-01-01"),
            ),
            DateRange(
                start_date=date.fromisoformat("2021-01-01"),
                end_date=date.fromisoformat("2022-01-01"),
            ),
        ],
        keyword_group_size=1,
    )


@pytest.mark.asyncio
async def test_batch_crawler_expands_country_keyword_date_combinations():
    settings = load_settings("config/config.yaml")
    crawler = BatchCrawler(settings, FakeBatchService())

    response = await crawler.run(build_request())

    assert response.total == 8
    assert response.succeeded == 8
    assert response.failed == 0


@pytest.mark.asyncio
async def test_batch_crawler_requeues_failed_task():
    settings = load_settings("config/config.yaml")
    crawler = BatchCrawler(settings, FakeBatchService(failures_before_success=1))
    request = BatchTrendRequest(
        countries=["JP"],
        keywords=["happiness"],
        date_ranges=[
            DateRange(
                start_date=date.fromisoformat("2020-01-01"),
                end_date=date.fromisoformat("2021-01-01"),
            )
        ],
    )

    response = await crawler.run(request)

    assert response.total == 1
    assert response.succeeded == 1
    assert response.results[0].attempts == 2


@pytest.mark.asyncio
async def test_batch_crawler_does_not_deadlock_with_small_queue_and_retry():
    settings = load_settings("config/config.yaml")
    settings.crawler.queue_max_size = 1
    settings.crawler.worker_count = 1
    settings.crawler.requeue_backoff_seconds = 0
    crawler = BatchCrawler(settings, FakeBatchService(failures_before_success=1))

    response = await asyncio.wait_for(crawler.run(build_request()), timeout=5)

    assert response.total == 8
    assert response.succeeded == 8
