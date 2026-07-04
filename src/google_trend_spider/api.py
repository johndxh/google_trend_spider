from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
from typing import AsyncIterator

import uvicorn
from fastapi import FastAPI, HTTPException

from google_trend_spider.config import Settings, load_settings
from google_trend_spider.google_client import GoogleTrendsApiError
from google_trend_spider.models import (
    BatchTrendRequest,
    BatchTrendResponse,
    CountryOption,
    TrendQuery,
    TrendResult,
    WidgetResult,
)
from google_trend_spider.service import DuplicateQueryInProgress, TrendSpiderService


def create_app(settings: Settings) -> FastAPI:
    service = TrendSpiderService(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await service.startup()
        yield
        await service.close()

    app = FastAPI(
        title=settings.app.name,
        version=settings.app.version,
        lifespan=lifespan,
    )

    @app.get(settings.api.routes.health)
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(settings.api.routes.interest_over_time, response_model=TrendResult)
    async def interest_over_time(query: TrendQuery, include_raw: bool = False) -> TrendResult:
        try:
            return await service.fetch_interest_over_time(query, include_raw=include_raw)
        except DuplicateQueryInProgress as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except GoogleTrendsApiError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error

    @app.post(
        settings.api.routes.batch_interest_over_time,
        response_model=BatchTrendResponse,
    )
    async def batch_interest_over_time(request: BatchTrendRequest) -> BatchTrendResponse:
        try:
            return await service.fetch_batch_interest_over_time(request)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.get(settings.api.routes.discover_countries, response_model=list[CountryOption])
    async def discover_countries() -> list[CountryOption]:
        try:
            return await service.discover_countries()
        except GoogleTrendsApiError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error

    @app.post(settings.api.routes.raw_widgets, response_model=WidgetResult)
    async def raw_widgets(query: TrendQuery) -> WidgetResult:
        try:
            return await service.fetch_widgets(query)
        except GoogleTrendsApiError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error

    return app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    settings = load_settings(args.config)
    uvicorn.run(
        create_app(settings),
        host=settings.server.host,
        port=settings.server.port,
        reload=settings.server.reload,
    )
