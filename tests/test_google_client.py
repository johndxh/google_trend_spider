import json
from datetime import date

import httpx
import pytest

from google_trend_spider.config import load_settings
from google_trend_spider.google_client import GoogleTrendsClient
from google_trend_spider.models import TrendPoint, TrendQuery, WidgetResult


@pytest.mark.asyncio
async def test_parse_timeline_maps_keywords():
    settings = load_settings("config/config.yaml")
    client = GoogleTrendsClient(settings)
    try:
        raw_data = {
            "default": {
                "timelineData": [
                    {
                        "time": "1577836800",
                        "formattedTime": "2020-01-01",
                        "formattedAxisTime": "2020-01-01 00:00:00",
                        "value": [25, 75],
                        "formattedValue": ["25", "75"],
                    }
                ]
            }
        }
        points = client._parse_timeline(raw_data, ["happiness", "joy"])
        assert points[0].values == {"happiness": 25, "joy": 75}
        assert points[0].timestamp == 1577836800
        assert points[0].date == "2020-01-01 00:00:00"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_interest_over_time_uses_configured_resolution(monkeypatch):
    settings = load_settings("config/config.yaml")
    settings.google_trends.request.resolution = "HOUR"
    client = GoogleTrendsClient(settings)
    query = TrendQuery(
        country="JP",
        keywords=["happiness"],
        start_date=date.fromisoformat("2020-01-01"),
        end_date=date.fromisoformat("2021-01-01"),
    )
    captured: dict[str, str] = {}

    async def fake_get_widgets(_query):
        return WidgetResult(
            query=_query,
            widgets=[{"id": "TIMESERIES", "request": {"resolution": "MONTH"}, "token": "abc"}],
        )

    async def fake_request_json(path, params, _query):
        captured["path"] = path
        captured["params"] = params
        return {"default": {"timelineData": []}}

    monkeypatch.setattr(client, "get_widgets", fake_get_widgets)
    monkeypatch.setattr(client, "_request_json", fake_request_json)

    try:
        await client.interest_over_time(query)
        request_payload = json.loads(captured["params"]["req"])
        assert request_payload["resolution"] == "HOUR"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_google_json_prefix_is_removed():
    settings = load_settings("config/config.yaml")
    client = GoogleTrendsClient(settings)
    try:
        payload = {"widgets": []}
        text = ")]}',\n" + json.dumps(payload)
        assert client._loads_google_json(text) == payload
    finally:
        await client.close()


def test_trend_point_derives_source_time_from_timestamp():
    point = TrendPoint.model_validate(
        {"date": "Jan 2020", "timestamp": 1577836800, "values": {"worry": 37}}
    )
    assert point.source_time == "2020-01-01 00:00:00"


def test_query_date_range_validation():
    with pytest.raises(ValueError):
        TrendQuery(
            country="JP",
            keywords=["happiness"],
            start_date=date.fromisoformat("2026-01-01"),
            end_date=date.fromisoformat("2020-01-01"),
        )


@pytest.mark.asyncio
async def test_manual_cookie_header_is_parsed_and_applied():
    settings = load_settings("config/config.yaml")
    settings.google_trends.cookies.enabled = True
    settings.google_trends.cookies.raw_cookie = "NID=abc; SID=def"
    settings.google_trends.cookies.values = {"CONSENT": "YES"}
    client = GoogleTrendsClient(settings)
    try:
        cookie_names = {cookie.name for cookie in client.client.cookies.jar}
        assert {"NID", "SID", "CONSENT"}.issubset(cookie_names)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_cookie_refresh_triggers_on_configured_status_code():
    settings = load_settings("config/config.yaml")
    client = GoogleTrendsClient(settings)
    try:
        request = httpx.Request("GET", "https://trends.google.com/trends/api/explore")
        response = httpx.Response(429, request=request)
        error = httpx.HTTPStatusError("too many requests", request=request, response=response)
        assert client._should_refresh_cookies(error) is True
    finally:
        await client.close()
