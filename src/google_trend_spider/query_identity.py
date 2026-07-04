from __future__ import annotations

import hashlib
import json

from google_trend_spider.models import TrendQuery


def build_query_payload(query: TrendQuery) -> dict[str, object]:
    return query.model_dump(mode="json")


def build_query_hash(query: TrendQuery, algorithm: str) -> str:
    payload = json.dumps(
        build_query_payload(query),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    hash_builder = hashlib.new(algorithm)
    hash_builder.update(payload.encode("utf-8"))
    return hash_builder.hexdigest()
