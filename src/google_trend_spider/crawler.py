from __future__ import annotations

import asyncio
from dataclasses import dataclass
from itertools import combinations

from google_trend_spider.config import Settings
from google_trend_spider.models import (
    BatchTaskResult,
    BatchTrendRequest,
    BatchTrendResponse,
    TrendQuery,
    TrendResult,
)
from google_trend_spider.query_identity import build_query_hash


@dataclass
class CrawlTask:
    task_id: str
    query_hash: str
    query: TrendQuery
    attempts: int = 0
    status: str = ""
    error: str | None = None
    result: TrendResult | None = None


class BatchCrawler:
    def __init__(self, settings: Settings, service):
        self.settings = settings
        self.service = service
        self.statuses = settings.crawler.statuses

    async def run(self, request: BatchTrendRequest) -> BatchTrendResponse:
        tasks = self._build_tasks(request)
        task_results: dict[str, CrawlTask] = {task.task_id: task for task in tasks}
        queue: asyncio.Queue[CrawlTask | None] = asyncio.Queue(
            maxsize=self.settings.crawler.queue_max_size
        )
        retry_queue: asyncio.Queue[CrawlTask | None] = asyncio.Queue()
        done_event = asyncio.Event()
        remaining = {"count": len(tasks)}
        remaining_lock = asyncio.Lock()
        workers = [
            asyncio.create_task(
                self._worker(
                    queue,
                    retry_queue,
                    task_results,
                    request.include_raw,
                    remaining,
                    remaining_lock,
                    done_event,
                )
            )
            for _ in range(self.settings.crawler.worker_count)
        ]
        retry_dispatcher = asyncio.create_task(
            self._retry_dispatcher(queue, retry_queue, done_event)
        )

        for task in tasks:
            await queue.put(task)

        await done_event.wait()

        for _ in workers:
            await queue.put(None)
        await asyncio.gather(*workers)
        await retry_queue.put(None)
        await retry_dispatcher

        results = [self._to_result(task_results[task.task_id]) for task in tasks]
        succeeded = sum(1 for result in results if result.status == self.statuses.succeeded)
        failed = sum(1 for result in results if result.status == self.statuses.failed)
        return BatchTrendResponse(
            total=len(results),
            succeeded=succeeded,
            failed=failed,
            results=results,
        )

    async def _worker(
        self,
        queue: asyncio.Queue[CrawlTask | None],
        retry_queue: asyncio.Queue[CrawlTask | None],
        task_results: dict[str, CrawlTask],
        include_raw: bool,
        remaining: dict[str, int],
        remaining_lock: asyncio.Lock,
        done_event: asyncio.Event,
    ) -> None:
        while True:
            task = await queue.get()
            if task is None:
                queue.task_done()
                break

            task.status = self.statuses.running
            task.attempts += 1
            task_results[task.task_id] = task

            try:
                task.result = await self.service.fetch_interest_over_time(
                    task.query, include_raw=include_raw
                )
                task.status = self.statuses.succeeded
                task.error = None
            except Exception as error:
                task.error = str(error)
                if task.attempts <= self.settings.crawler.max_requeue_attempts:
                    task.status = self.statuses.retrying
                    task_results[task.task_id] = task
                    await retry_queue.put(task)
                else:
                    task.status = self.statuses.failed
                    await self._mark_terminal(remaining, remaining_lock, done_event)
            else:
                await self._mark_terminal(remaining, remaining_lock, done_event)
            finally:
                task_results[task.task_id] = task
                queue.task_done()

    async def _retry_dispatcher(
        self,
        queue: asyncio.Queue[CrawlTask | None],
        retry_queue: asyncio.Queue[CrawlTask | None],
        done_event: asyncio.Event,
    ) -> None:
        while True:
            task = await retry_queue.get()
            if task is None:
                retry_queue.task_done()
                break
            await asyncio.sleep(self.settings.crawler.requeue_backoff_seconds)
            if not done_event.is_set():
                await queue.put(task)
            retry_queue.task_done()

    async def _mark_terminal(
        self,
        remaining: dict[str, int],
        remaining_lock: asyncio.Lock,
        done_event: asyncio.Event,
    ) -> None:
        async with remaining_lock:
            remaining["count"] -= 1
            if remaining["count"] <= 0:
                done_event.set()

    def _build_tasks(self, request: BatchTrendRequest) -> list[CrawlTask]:
        keyword_groups = self._build_keyword_groups(request)
        tasks: list[CrawlTask] = []
        for country in request.countries:
            for keyword_group in keyword_groups:
                for date_range in request.date_ranges:
                    query = TrendQuery(
                        country=country,
                        keywords=list(keyword_group),
                        start_date=date_range.start_date,
                        end_date=date_range.end_date,
                        category=request.category,
                        property=request.property,
                    )
                    query_hash = build_query_hash(
                        query, self.settings.storage.database.query_hash_algorithm
                    )
                    task_id = str(len(tasks) + 1)
                    tasks.append(
                        CrawlTask(
                            task_id=task_id,
                            query_hash=query_hash,
                            query=query,
                            status=self.statuses.queued,
                        )
                    )
        return tasks

    def _build_keyword_groups(self, request: BatchTrendRequest) -> list[tuple[str, ...]]:
        group_size = request.keyword_group_size or self.settings.crawler.keyword_group_size
        if group_size <= 0:
            raise ValueError("keyword_group_size must be greater than 0")
        if group_size >= len(request.keywords):
            return [tuple(request.keywords)]
        return list(combinations(request.keywords, group_size))

    def _to_result(self, task: CrawlTask) -> BatchTaskResult:
        return BatchTaskResult(
            task_id=task.task_id,
            query_hash=task.query_hash,
            status=task.status,
            attempts=task.attempts,
            query=task.query,
            point_count=len(task.result.points) if task.result else 0,
            error=task.error,
            result=task.result,
        )
