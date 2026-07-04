from __future__ import annotations

import argparse
import asyncio
import json
from datetime import date

from loguru import logger

from google_trend_spider.config import load_settings
from google_trend_spider.google_client import GoogleTrendsClient
from google_trend_spider.input_files import InputFileReader
from google_trend_spider.models import BatchTrendRequest, DateRange, TrendQuery
from google_trend_spider.service import TrendSpiderService


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--country", action="append")
    parser.add_argument("--keyword", action="append")
    parser.add_argument("--start-date", type=date.fromisoformat)
    parser.add_argument("--end-date", type=date.fromisoformat)
    parser.add_argument("--date-range", action="append")
    parser.add_argument("--category", type=int)
    parser.add_argument("--property")
    parser.add_argument("--keyword-group-size", type=int)
    parser.add_argument("--include-raw", action="store_true")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--from-input-files", action="store_true")
    parser.add_argument("--init-input-files", action="store_true")
    parser.add_argument("--discover-countries", action="store_true")
    return parser.parse_args()


async def run() -> None:
    args = parse_args()
    settings = load_settings(args.config)
    input_reader = InputFileReader(settings)
    if args.init_input_files:
        input_reader.ensure_sample_files()
        logger.info("Initialized input files at {}", input_reader.directory)
        return
    if args.discover_countries:
        await discover_and_write_countries(settings, input_reader)
        return

    service = TrendSpiderService(settings)
    try:
        await service.startup()
        if args.from_input_files:
            request = input_reader.build_batch_request(
                keyword_group_size=args.keyword_group_size,
                include_raw=args.include_raw,
                category=args.category,
                property_name=args.property,
            )
            response = await service.fetch_batch_interest_over_time(request)
            logger.info("Batch response: {}", json.dumps(response.model_dump(mode="json"), ensure_ascii=False, indent=2))
        elif is_batch_request(args):
            request = BatchTrendRequest(
                countries=args.country,
                keywords=args.keyword,
                date_ranges=build_date_ranges(args),
                category=args.category,
                property=args.property,
                keyword_group_size=args.keyword_group_size,
                include_raw=args.include_raw,
            )
            response = await service.fetch_batch_interest_over_time(request)
            logger.info("Batch response: {}", json.dumps(response.model_dump(mode="json"), ensure_ascii=False, indent=2))
        else:
            validate_single_args(args)
            query = TrendQuery(
                country=args.country[0],
                keywords=args.keyword,
                start_date=args.start_date,
                end_date=args.end_date,
                category=args.category,
                property=args.property,
            )
            result = await service.fetch_interest_over_time(
                query, include_raw=args.include_raw
            )
            if args.write:
                output_path = service.write_result(result)
                logger.info("Wrote result to {}", output_path)
            else:
                logger.info("Single result: {}", json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
    finally:
        await service.close()


async def discover_and_write_countries(settings, input_reader: InputFileReader) -> None:
    client = GoogleTrendsClient(settings)
    try:
        countries = await client.discover_countries()
        output_path = input_reader.write_available_countries(countries)
        logger.info("Wrote country list to {}", output_path)
    finally:
        await client.close()


def is_batch_request(args: argparse.Namespace) -> bool:
    validate_query_args(args)
    return (
        len(args.country or []) > 1
        or len(args.keyword or []) > 1
        or bool(args.date_range)
        or args.keyword_group_size is not None
    )


def build_date_ranges(args: argparse.Namespace) -> list[DateRange]:
    if args.date_range:
        return [parse_date_range(value) for value in args.date_range]
    if args.start_date is None or args.end_date is None:
        raise ValueError("--start-date and --end-date are required when --date-range is not set")
    return [DateRange(start_date=args.start_date, end_date=args.end_date)]


def parse_date_range(value: str) -> DateRange:
    start, separator, end = value.partition(":")
    if not separator:
        raise ValueError("--date-range must use START:END format")
    return DateRange(
        start_date=date.fromisoformat(start),
        end_date=date.fromisoformat(end),
    )


def validate_query_args(args: argparse.Namespace) -> None:
    if not args.country:
        raise ValueError("--country is required unless --from-input-files is used")
    if not args.keyword:
        raise ValueError("--keyword is required unless --from-input-files is used")


def validate_single_args(args: argparse.Namespace) -> None:
    validate_query_args(args)
    if args.start_date is None or args.end_date is None:
        raise ValueError("--start-date and --end-date are required")


def main() -> None:
    asyncio.run(run())
