from __future__ import annotations

from datetime import datetime
from pathlib import Path

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from google_trend_spider.config import Settings
from google_trend_spider.models import CacheState, TrendPoint, TrendQuery, TrendResult


class TrendDatabase:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.metadata = MetaData()
        self._country_data_map: dict[str, tuple[str, str, str]] | None = None
        self.query_table = self._build_query_table()
        self.point_table = self._build_point_table()
        self.engine: AsyncEngine | None = None
        self.session_factory: async_sessionmaker | None = None

    async def connect(self) -> None:
        if not self.settings.storage.database.enabled:
            return
        self.engine = create_async_engine(
            self.settings.storage.database.url,
            echo=self.settings.storage.database.echo,
            pool_pre_ping=self.settings.storage.database.pool_pre_ping,
        )
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        if self.settings.storage.database.create_tables_on_startup:
            await self._ensure_database_exists()
            async with self.engine.begin() as connection:
                await connection.run_sync(self.metadata.create_all)
            await self._ensure_table_schema()

    async def close(self) -> None:
        if self.engine is not None:
            await self.engine.dispose()

    async def _ensure_database_exists(self) -> None:
        database_url = make_url(self.settings.storage.database.url)
        if database_url.get_backend_name() != "mysql" or not database_url.database:
            return

        admin_url = database_url.set(database="mysql")
        admin_engine = create_async_engine(admin_url)
        try:
            async with admin_engine.begin() as connection:
                await connection.execute(
                    text(
                        f"CREATE DATABASE IF NOT EXISTS {database_url.database}"
                    )
                )
        finally:
            await admin_engine.dispose()

    async def _ensure_table_schema(self) -> None:
        if self.engine is None:
            return
        async with self.engine.begin() as connection:
            await connection.run_sync(self._ensure_table_schema_sync)

    def _ensure_table_schema_sync(self, connection) -> None:
        inspector = inspect(connection)
        preparer = connection.dialect.identifier_preparer
        for table in (self.query_table, self.point_table):
            if not inspector.has_table(table.name):
                continue
            existing_columns = {
                column["name"] for column in inspector.get_columns(table.name)
            }
            for column in table.columns:
                if column.name in existing_columns:
                    continue
                table_name = preparer.quote(table.name)
                column_name = preparer.quote(column.name)
                if column.name == "country":
                    statement = text(
                        f"ALTER TABLE {table_name} ADD COLUMN {column_name} VARCHAR(16) NOT NULL DEFAULT ''"
                    )
                else:
                    column_type = column.type.compile(dialect=connection.dialect)
                    statement_text = f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}"
                    if not column.nullable:
                        statement_text += " NOT NULL"
                    if column.server_default is not None:
                        default_value = column.server_default.arg
                        statement_text += f" DEFAULT {default_value}"
                    statement = text(statement_text)
                connection.execute(statement)

    async def get_result(self, query_hash: str, query: TrendQuery) -> TrendResult | None:
        if self.session_factory is None:
            return None
        async with self.session_factory() as session:
            query_result = await session.execute(
                select(self.query_table).where(self.query_table.c.query_hash == query_hash)
            )
            query_row = query_result.mappings().first()
            if query_row is None:
                return None
            if query_row["status"] not in {
                CacheState.success_with_data,
                CacheState.success_empty,
            }:
                return None
            if query_row["status"] == CacheState.success_empty:
                return TrendResult(query=query, points=[], raw=None)

            point_result = await session.execute(
                select(self.point_table)
                .where(self.point_table.c.query_hash == query_hash)
                .order_by(self.point_table.c.timestamp, self.point_table.c.keyword)
            )
            point_rows = point_result.mappings().all()
            return TrendResult(
                query=query,
                points=self._build_points(point_rows),
                raw=None,
            )

    async def save_result(self, query_hash: str, result: TrendResult) -> None:
        if self.session_factory is None:
            return
        now = datetime.utcnow()
        point_count = sum(len(point.values) for point in result.points)
        status = (
            CacheState.success_with_data
            if point_count
            else CacheState.success_empty
        )
        async with self.session_factory() as session:
            query_statement = insert(self.query_table).values(
                query_hash=query_hash,
                country=self._resolve_country_code(result.query.country),
                country_name_en=self._resolve_country_name_en(result.query.country),
                country_name_zh=self._resolve_country_name_zh(result.query.country),
                keyword_group=",".join(result.query.keywords),
                category=result.query.category,
                property=result.query.property,
                status=status,
                point_count=point_count,
                last_error=None,
                created_at=now,
                updated_at=now,
            )
            await session.execute(
                query_statement.on_duplicate_key_update(
                    country=query_statement.inserted.country,
                    country_name_en=query_statement.inserted.country_name_en,
                    country_name_zh=query_statement.inserted.country_name_zh,
                    status=query_statement.inserted.status,
                    point_count=query_statement.inserted.point_count,
                    last_error=None,
                    updated_at=now,
                )
            )
            for point in result.points:
                for keyword, value in point.values.items():
                    point_statement = insert(self.point_table).values(
                        query_hash=query_hash,
                        country=self._resolve_country_code(result.query.country),
                        country_name_en=self._resolve_country_name_en(result.query.country),
                        country_name_zh=self._resolve_country_name_zh(result.query.country),
                        timestamp=point.timestamp,
                        date_label=point.date,
                        source_time=point.source_time,
                        keyword=keyword,
                        value=value,
                        formatted_value=point.formatted_values.get(keyword),
                        is_partial=point.is_partial,
                        created_at=now,
                        updated_at=now,
                    )
                    await session.execute(
                        point_statement.on_duplicate_key_update(
                            country=point_statement.inserted.country,
                            country_name_en=point_statement.inserted.country_name_en,
                            country_name_zh=point_statement.inserted.country_name_zh,
                            date_label=point_statement.inserted.date_label,
                            source_time=point_statement.inserted.source_time,
                            value=point_statement.inserted.value,
                            formatted_value=point_statement.inserted.formatted_value,
                            is_partial=point_statement.inserted.is_partial,
                            updated_at=now,
                        )
                    )
            await session.commit()

    async def save_failure(
        self, query_hash: str, query: TrendQuery, error_message: str
    ) -> None:
        if self.session_factory is None:
            return
        now = datetime.utcnow()
        async with self.session_factory() as session:
            query_statement = insert(self.query_table).values(
                query_hash=query_hash,
                country=self._resolve_country_code(query.country),
                country_name_en=self._resolve_country_name_en(query.country),
                country_name_zh=self._resolve_country_name_zh(query.country),
                keyword_group=",".join(query.keywords),
                category=query.category,
                property=query.property,
                status=CacheState.failed,
                point_count=0,
                last_error=error_message,
                created_at=now,
                updated_at=now,
            )
            await session.execute(
                query_statement.on_duplicate_key_update(
                    country=query_statement.inserted.country,
                    country_name_en=query_statement.inserted.country_name_en,
                    country_name_zh=query_statement.inserted.country_name_zh,
                    status=query_statement.inserted.status,
                    point_count=0,
                    last_error=error_message,
                    updated_at=now,
                )
            )
            await session.commit()

    def _resolve_country_code(self, country: str) -> str:
        normalized_country = country.strip().upper()
        if not normalized_country:
            return ""
        return normalized_country

    def _resolve_country_name_en(self, country: str) -> str:
        normalized_country = country.strip().upper()
        if not normalized_country:
            return ""
        if self._country_data_map is None:
            self._country_data_map = self._load_country_data_map()
        return self._country_data_map.get(normalized_country, (normalized_country, normalized_country, normalized_country))[1]

    def _resolve_country_name_zh(self, country: str) -> str:
        normalized_country = country.strip().upper()
        if not normalized_country:
            return ""
        if self._country_data_map is None:
            self._country_data_map = self._load_country_data_map()
        return self._country_data_map.get(normalized_country, (normalized_country, normalized_country, normalized_country))[2]

    def _resolve_country_name(self, country: str) -> str:
        return self._resolve_country_name_zh(country)

    def _load_country_data_map(self) -> dict[str, tuple[str, str, str]]:
        directory = Path(self.settings.input_files.directory)
        english_path = directory / self.settings.input_files.available_countries_file
        chinese_path = directory / "available_countries_zh.txt"
        english_map: dict[str, str] = {}
        chinese_map: dict[str, str] = {}

        if english_path.exists():
            with english_path.open("r", encoding="utf-8") as file:
                for raw_line in file:
                    line = raw_line.strip()
                    if not line:
                        continue
                    parts = line.split(None, 1)
                    if len(parts) != 2:
                        continue
                    code, name = parts
                    english_map[code.strip().upper()] = name.strip()

        if chinese_path.exists():
            with chinese_path.open("r", encoding="utf-8") as file:
                for raw_line in file:
                    line = raw_line.strip()
                    if not line:
                        continue
                    parts = line.split(None, 1)
                    if len(parts) != 2:
                        continue
                    code, name = parts
                    chinese_map[code.strip().upper()] = name.strip()

        codes = set(english_map) | set(chinese_map)
        return {
            code: (
                code,
                english_map.get(code, code),
                chinese_map.get(code, code),
            )
            for code in codes
        }

    def _build_points(self, rows) -> list[TrendPoint]:
        points_by_timestamp: dict[int | None, TrendPoint] = {}
        for row in rows:
            timestamp = row["timestamp"]
            point = points_by_timestamp.get(timestamp)
            if point is None:
                point = TrendPoint(
                    date=row["date_label"],
                    timestamp=timestamp,
                    source_time=row.get("source_time"),
                    values={},
                    formatted_values={},
                    is_partial=row["is_partial"],
                )
                points_by_timestamp[timestamp] = point
            point.values[row["keyword"]] = row["value"]
            if row["formatted_value"] is not None:
                point.formatted_values[row["keyword"]] = row["formatted_value"]
        return list(points_by_timestamp.values())

    def _build_query_table(self) -> Table:
        return Table(
            self.settings.storage.database.query_table,
            self.metadata,
            Column("query_hash", String(128), primary_key=True),
            Column("country", String(16), nullable=False, index=True, server_default=""),
            Column("country_name_en", String(128), nullable=False, server_default=""),
            Column("country_name_zh", String(128), nullable=False, server_default=""),
            Column("keyword_group", Text, nullable=False),
            Column("category", Integer, nullable=True),
            Column("property", String(128), nullable=True),
            Column("status", String(32), nullable=False, index=True),
            Column("point_count", Integer, nullable=False),
            Column("last_error", Text, nullable=True),
            Column("created_at", DateTime, nullable=False),
            Column("updated_at", DateTime, nullable=False),
        )

    def _build_point_table(self) -> Table:
        return Table(
            self.settings.storage.database.point_table,
            self.metadata,
            Column("id", BigInteger, primary_key=True, autoincrement=True),
            Column(
                "query_hash",
                String(128),
                ForeignKey(f"{self.settings.storage.database.query_table}.query_hash"),
                nullable=False,
                index=True,
            ),
            Column("country", String(16), nullable=False, index=True, server_default=""),
            Column("country_name_en", String(128), nullable=False, server_default=""),
            Column("country_name_zh", String(128), nullable=False, server_default=""),
            Column("timestamp", BigInteger, nullable=True, index=True),
            Column("date_label", Text, nullable=False),
            Column("source_time", Text, nullable=True),
            Column("keyword", String(255), nullable=False, index=True),
            Column("value", Integer, nullable=False),
            Column("formatted_value", String(64), nullable=True),
            Column("is_partial", Boolean, nullable=True),
            Column("created_at", DateTime, nullable=False),
            Column("updated_at", DateTime, nullable=False),
            UniqueConstraint("query_hash", "timestamp", "keyword"),
        )
