from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import urljoin

import httpx

from google_trend_spider.config import Settings
from google_trend_spider.models import (
    CountryOption,
    TrendPoint,
    TrendQuery,
    TrendResult,
    WidgetResult,
)


class GoogleTrendsApiError(RuntimeError):
    pass


class GoogleTrendsClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._warmed_up = False
        self._cookie_refresh_lock = asyncio.Lock()
        timeout = httpx.Timeout(settings.google_trends.request.timeout_seconds)
        self.client = httpx.AsyncClient(
            base_url=settings.google_trends.base_url,
            timeout=timeout,
            headers=settings.google_trends.request.headers,
            follow_redirects=True,
        )
        self._apply_manual_cookies()

    async def close(self) -> None:
        await self.client.aclose()

    async def get_widgets(self, query: TrendQuery) -> WidgetResult:
        await self._warmup(query)
        explore_payload = self._build_explore_payload(query)
        params = {
            **self.settings.google_trends.request.params,
            "req": json.dumps(explore_payload, separators=(",", ":")),
        }
        data = await self._request_json(
            self.settings.google_trends.explore_path, params, query
        )
        widgets = data.get("widgets", [])
        return WidgetResult(query=query, widgets=widgets)

    async def interest_over_time(self, query: TrendQuery, include_raw: bool = False) -> TrendResult:
        widgets = await self.get_widgets(query)
        widget = self._find_widget(
            widgets.widgets, self.settings.google_trends.widget_ids["timeseries"]
        )
        path = self.settings.google_trends.widget_paths["timeseries"]
        raw_data = await self._request_timeseries_data(widget["request"], path, query, widget["token"])
        points = self._parse_timeline(raw_data, query.keywords)
        return TrendResult(query=query, points=points, raw=raw_data if include_raw else None)

    async def discover_countries(self) -> list[CountryOption]:
        await self._warmup_geo()
        data = await self._request_json(
            self.settings.google_trends.geo_picker_path,
            self.settings.google_trends.request.params,
        )
        countries = [
            CountryOption(code=item["id"], name=item["name"])
            for item in data.get("children", [])
            if item.get("id") and item.get("name")
        ]
        countries.sort(key=lambda country: country.code)
        if self.settings.input_files.include_worldwide:
            countries.insert(
                0,
                CountryOption(
                    code=self.settings.input_files.worldwide_code,
                    name=self.settings.input_files.worldwide_name,
                ),
            )
        return countries

    def _build_explore_payload(self, query: TrendQuery) -> dict[str, Any]:
        query_config = self.settings.query
        time_range = query_config.time_range_template.format(
            start=query.start_date.strftime(query_config.accepted_time_format),
            end=query.end_date.strftime(query_config.accepted_time_format),
        )
        comparison_items = [
            {
                "keyword": keyword,
                "geo": query.country.upper(),
                "time": time_range,
            }
            for keyword in query.keywords
        ]
        return {
            "comparisonItem": comparison_items,
            "category": query.category
            if query.category is not None
            else query_config.default_category,
            "property": query.property
            if query.property is not None
            else query_config.default_property,
        }

    async def _request_json(
        self, path: str, params: dict[str, Any], query: TrendQuery | None = None
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        refresh_count = 0
        for attempt in range(self.settings.google_trends.request.max_retries):
            try:
                if self.settings.google_trends.cookies.refresh_before_each_request and query:
                    await self._refresh_cookies(query)
                response = await self.client.request(
                    self.settings.google_trends.request.method,
                    urljoin(self.settings.google_trends.base_url, path),
                    params=params,
                )
                response.raise_for_status()
                return self._loads_google_json(response.text)
            except (httpx.HTTPError, json.JSONDecodeError, GoogleTrendsApiError) as error:
                last_error = error
                if (
                    query is not None
                    and self._should_refresh_cookies(error)
                    and refresh_count
                    < self.settings.google_trends.cookies.max_refreshes_per_request
                ):
                    refresh_count += 1
                    await self._refresh_cookies(query)
                if attempt + 1 < self.settings.google_trends.request.max_retries:
                    await asyncio.sleep(
                        self.settings.google_trends.request.retry_backoff_seconds
                        * (attempt + 1)
                    )
        raise GoogleTrendsApiError(str(last_error))

    async def _warmup(self, query: TrendQuery, force: bool = False) -> None:
        if self._warmed_up and not force:
            return
        params = {
            **self.settings.google_trends.request.warmup_params,
            "date": self.settings.query.time_range_template.format(
                start=query.start_date.strftime(self.settings.query.accepted_time_format),
                end=query.end_date.strftime(self.settings.query.accepted_time_format),
            ),
            "geo": query.country.upper(),
            "q": ",".join(query.keywords),
        }
        try:
            await self.client.request(
                self.settings.google_trends.request.method,
                urljoin(
                    self.settings.google_trends.base_url,
                    self.settings.google_trends.warmup_path,
                ),
                params=params,
            )
        finally:
            self._warmed_up = True

    async def _warmup_geo(self) -> None:
        if self._warmed_up:
            return
        try:
            await self.client.request(
                self.settings.google_trends.request.method,
                urljoin(
                    self.settings.google_trends.base_url,
                    self.settings.google_trends.warmup_path,
                ),
                params=self.settings.google_trends.request.warmup_params,
            )
        finally:
            self._warmed_up = True

    async def _refresh_cookies(self, query: TrendQuery) -> None:
        async with self._cookie_refresh_lock:
            if self.settings.google_trends.cookies.clear_session_on_refresh:
                self.client.cookies.clear()
            self._apply_manual_cookies()
            self._warmed_up = False
            await self._warmup(query, force=True)

    def _apply_manual_cookies(self) -> None:
        cookie_config = self.settings.google_trends.cookies
        cookies = {
            **self._parse_cookie_header(cookie_config.raw_cookie),
            **cookie_config.values,
        }
        if not cookie_config.enabled and not cookies:
            return
        for name, value in cookies.items():
            if name and value:
                self.client.cookies.set(
                    name,
                    value,
                    domain=cookie_config.domain,
                    path=cookie_config.path,
                )

    def _parse_cookie_header(self, raw_cookie: str) -> dict[str, str]:
        cookies: dict[str, str] = {}
        for item in raw_cookie.split(";"):
            name, separator, value = item.strip().partition("=")
            if separator:
                cookies[name.strip()] = value.strip()
        return cookies

    def _should_refresh_cookies(self, error: Exception) -> bool:
        cookie_config = self.settings.google_trends.cookies
        if isinstance(error, httpx.HTTPStatusError):
            return error.response.status_code in cookie_config.refresh_on_status_codes
        if isinstance(error, GoogleTrendsApiError):
            return (
                cookie_config.refresh_on_html_response
                and "HTML instead of JSON" in str(error)
            )
        return False

    def _loads_google_json(self, text: str) -> dict[str, Any]:
        payload = text.strip()
        trim_prefixes = sorted(
            self.settings.google_trends.request.trim_prefixes,
            key=lambda value: len(value.strip()),
            reverse=True,
        )
        for trim_prefix in trim_prefixes:
            normalized_prefix = trim_prefix.strip()
            if payload.startswith(normalized_prefix):
                payload = payload[len(normalized_prefix) :].strip()
                break
        if payload.startswith("<"):
            raise GoogleTrendsApiError("Google Trends returned HTML instead of JSON")
        return json.loads(payload)

    def _find_widget(self, widgets: list[dict[str, Any]], widget_id: str) -> dict[str, Any]:
        for widget in widgets:
            if widget.get("id") == widget_id:
                return widget
        raise GoogleTrendsApiError(f"Google Trends widget not found: {widget_id}")

    async def _request_timeseries_data(
        self, widget_request: dict[str, Any], path: str, query: TrendQuery, token: str
    ) -> dict[str, Any]:
        resolutions = [self.settings.google_trends.request.resolution]
        if self.settings.google_trends.request.resolution != "MONTH":
            resolutions.append("MONTH")

        last_error: Exception | None = None
        for resolution in resolutions:
            params = {
                **self.settings.google_trends.request.params,
                "req": json.dumps(
                    self._build_timeseries_request(widget_request, resolution),
                    separators=(",", ":"),
                ),
                "token": token,
            }
            try:
                return await self._request_json(path, params, query)
            except GoogleTrendsApiError as error:
                last_error = error
                if resolution == resolutions[-1]:
                    raise
        if last_error is not None:
            raise GoogleTrendsApiError(str(last_error))
        raise GoogleTrendsApiError("Unable to fetch Google Trends timeseries data")

    def _build_timeseries_request(
        self, widget_request: dict[str, Any], resolution: str
    ) -> dict[str, Any]:
        request = dict(widget_request)
        request["resolution"] = resolution
        return request

    def _parse_timeline(self, raw_data: dict[str, Any], keywords: list[str]) -> list[TrendPoint]:
        timeline_data = raw_data.get("default", {}).get("timelineData", [])
        points: list[TrendPoint] = []
        for item in timeline_data:
            values = item.get("value", [])
            formatted_values = item.get("formattedValue", [])
            timestamp_value = item.get("time")
            try:
                timestamp = int(timestamp_value) if timestamp_value not in {None, ""} else None
            except (TypeError, ValueError):
                timestamp = None
            source_time = (
                item.get("formattedAxisTime")
                or item.get("formattedTime")
                or item.get("time")
                or ""
            )
            points.append(
                TrendPoint(
                    date=source_time,
                    timestamp=timestamp,
                    source_time=source_time,
                    values={
                        keyword: int(values[index])
                        for index, keyword in enumerate(keywords)
                        if index < len(values)
                    },
                    formatted_values={
                        keyword: str(formatted_values[index])
                        for index, keyword in enumerate(keywords)
                        if index < len(formatted_values)
                    },
                    is_partial=item.get("isPartial"),
                )
            )
        return points
