from __future__ import annotations

import json

from redis.asyncio import Redis

from google_trend_spider.config import Settings
from google_trend_spider.models import CacheState, TrendResult


class TrendCache:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client: Redis | None = None

    async def connect(self) -> None:
        if not self.settings.storage.cache.enabled:
            return
        self.client = Redis.from_url(
            self.settings.storage.cache.url,
            encoding=self.settings.storage.cache.encoding,
            decode_responses=self.settings.storage.cache.decode_responses,
        )
        await self.client.ping()

    async def close(self) -> None:
        if self.client is not None:
            await self.client.aclose()

    async def get_result(self, query_hash: str) -> TrendResult | None:
        if self.client is None:
            return None
        state = await self.get_state(query_hash)
        if state not in {CacheState.success_with_data, CacheState.success_empty}:
            return None
        payload = await self.client.get(self._result_key(query_hash))
        if payload is None:
            return None
        return TrendResult.model_validate_json(payload)

    async def set_result(self, query_hash: str, result: TrendResult) -> None:
        if self.client is None:
            return
        state = (
            CacheState.success_with_data
            if result.points
            else CacheState.success_empty
        )
        await self.client.set(
            self._result_key(query_hash),
            json.dumps(result.model_dump(mode="json"), ensure_ascii=False),
            ex=self.settings.storage.cache.result_ttl_seconds,
        )
        await self.set_state(query_hash, state)

    async def get_state(self, query_hash: str) -> str | None:
        if self.client is None:
            return None
        return await self.client.get(self._state_key(query_hash))

    async def set_state(self, query_hash: str, state: str) -> None:
        if self.client is None:
            return
        await self.client.set(
            self._state_key(query_hash),
            state,
            ex=self.settings.storage.cache.result_ttl_seconds,
        )

    async def mark_failed(self, query_hash: str) -> None:
        await self.set_state(query_hash, CacheState.failed)

    async def acquire_lock(self, query_hash: str) -> bool:
        if self.client is None:
            return True
        acquired = await self.client.set(
            self._lock_key(query_hash),
            query_hash,
            ex=self.settings.storage.cache.lock_ttl_seconds,
            nx=True,
        )
        return bool(acquired)

    async def release_lock(self, query_hash: str) -> None:
        if self.client is None:
            return
        await self.client.delete(self._lock_key(query_hash))

    def _result_key(self, query_hash: str) -> str:
        return f"{self.settings.storage.cache.result_key_prefix}:{query_hash}"

    def _lock_key(self, query_hash: str) -> str:
        return f"{self.settings.storage.cache.lock_key_prefix}:{query_hash}"

    def _state_key(self, query_hash: str) -> str:
        return f"{self.settings.storage.cache.state_key_prefix}:{query_hash}"
