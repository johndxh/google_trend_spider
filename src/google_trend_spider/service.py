from __future__ import annotations

import json
from pathlib import Path
import asyncio

from loguru import logger

from google_trend_spider.cache import TrendCache
from google_trend_spider.config import Settings
from google_trend_spider.crawler import BatchCrawler
from google_trend_spider.database import TrendDatabase
from google_trend_spider.google_client import GoogleTrendsClient
from google_trend_spider.models import (
    BatchTrendRequest,
    BatchTrendResponse,
    CountryOption,
    TrendQuery,
    TrendResult,
    WidgetResult,
)
from google_trend_spider.query_identity import build_query_hash


class DuplicateQueryInProgress(RuntimeError):
    pass


class TrendSpiderService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = GoogleTrendsClient(settings)
        self.cache = TrendCache(settings)
        self.database = TrendDatabase(settings)

    async def startup(self) -> None:
        await self.cache.connect()
        await self.database.connect()

    async def close(self) -> None:
        await self.database.close()
        await self.cache.close()
        await self.client.close()

    async def fetch_interest_over_time(
        self, query: TrendQuery, include_raw: bool = False
    ) -> TrendResult:
        query_hash = build_query_hash(
            query, self.settings.storage.database.query_hash_algorithm
        )
        task_name = self._format_query_task_name(query)
        cached_result = await self.cache.get_result(query_hash)
        if cached_result is not None:
            await self._persist_result(query_hash, cached_result, cached_result.query)
            logger.success("Task request succeeded: {} (served from cache)", task_name)
            return self._shape_result(cached_result, include_raw)

        stored_result = await self.database.get_result(query_hash, query)
        if stored_result is not None:
            await self.cache.set_result(query_hash, stored_result)
            logger.success("Task request succeeded: {} (served from database)", task_name)
            return self._shape_result(stored_result, include_raw)

        lock_acquired = await self.cache.acquire_lock(query_hash)
        if not lock_acquired:
            result = await self._wait_for_duplicate_result(query_hash, query)
            if result is None:
                logger.error("Task request failed: {} (duplicate in progress)", task_name)
                raise DuplicateQueryInProgress("same query is already being fetched")
            logger.success("Task request succeeded: {} (shared duplicate result)", task_name)
            return self._shape_result(result, include_raw)

        try:
            fetched_result = await self.client.interest_over_time(query, include_raw=True)
            persisted_result = TrendResult(
                query=fetched_result.query,
                points=fetched_result.points,
                raw=None,
            )
            await self.database.save_result(query_hash, persisted_result)
            await self.cache.set_result(query_hash, persisted_result)
            logger.success("Task request succeeded: {}", task_name)
            return self._shape_result(fetched_result, include_raw)
        except Exception as error:
            await self.database.save_failure(query_hash, query, str(error))
            await self.cache.mark_failed(query_hash)
            logger.exception("Task request failed: {}", task_name)
            raise
        finally:
            await self.cache.release_lock(query_hash)

    async def fetch_widgets(self, query: TrendQuery) -> WidgetResult:
        return await self.client.get_widgets(query)

    async def fetch_batch_interest_over_time(
        self, request: BatchTrendRequest
    ) -> BatchTrendResponse:
        task_name = self._format_batch_task_name(request)
        try:
            crawler = BatchCrawler(self.settings, self)
            response = await crawler.run(request)
            logger.success("Batch task request succeeded: {}", task_name)
            return response
        except Exception:
            logger.exception("Batch task request failed: {}", task_name)
            raise

    async def discover_countries(self) -> list[CountryOption]:
        return await self.client.discover_countries()

    async def _wait_for_duplicate_result(
        self, query_hash: str, query: TrendQuery
    ) -> TrendResult | None:
        for _ in range(self.settings.storage.cache.duplicate_wait_attempts):
            await asyncio.sleep(self.settings.storage.cache.duplicate_wait_seconds)
            cached_result = await self.cache.get_result(query_hash)
            if cached_result is not None:
                return cached_result
            stored_result = await self.database.get_result(query_hash, query)
            if stored_result is not None:
                await self.cache.set_result(query_hash, stored_result)
                return stored_result
        return None

    def _shape_result(self, result: TrendResult, include_raw: bool) -> TrendResult:
        if include_raw:
            return result
        return TrendResult(query=result.query, points=result.points, raw=None)

    async def _persist_result(
        self, query_hash: str, result: TrendResult, query: TrendQuery
    ) -> None:
        persisted_result = TrendResult(
            query=query,
            points=result.points,
            raw=None,
        )
        await self.database.save_result(query_hash, persisted_result)

    def _format_query_task_name(self, query: TrendQuery) -> str:
        keywords = ",".join(query.keywords)
        return (
            f"country={query.country.upper()} keywords={keywords} "
            f"date={query.start_date.isoformat()}:{query.end_date.isoformat()}"
        )

    def _format_batch_task_name(self, request: BatchTrendRequest) -> str:
        countries = ",".join(request.countries or [])
        keywords = ",".join(request.keywords or [])
        date_ranges = ",".join(
            f"{entry.start_date.isoformat()}:{entry.end_date.isoformat()}"
            for entry in request.date_ranges
        )
        return (
            f"countries={countries} keywords={keywords} "
            f"date_ranges={date_ranges or 'default'}"
        )

    def write_result(self, result: TrendResult) -> Path:
        output_dir = Path(self.settings.storage.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        filename = self._build_output_name(result.query)
        output_path = output_dir / filename
        indent = 2 if self.settings.storage.write_pretty_json else None
        with output_path.open("w", encoding="utf-8") as file:
            json.dump(result.model_dump(mode="json"), file, ensure_ascii=False, indent=indent)
        return output_path

    def _build_output_name(self, query: TrendQuery) -> str:
        keyword_part = "_".join(keyword.replace(" ", "-") for keyword in query.keywords)
        return (
            f"{query.country.upper()}_{keyword_part}_"
            f"{query.start_date.isoformat()}_{query.end_date.isoformat()}."
            f"{self.settings.storage.output_extension}"
        )
