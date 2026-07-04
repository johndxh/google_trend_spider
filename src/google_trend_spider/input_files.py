from __future__ import annotations

from pathlib import Path

from google_trend_spider.config import Settings
from google_trend_spider.models import BatchTrendRequest, CountryOption, DateRange


class InputFileReader:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.directory = Path(settings.input_files.directory)

    def build_batch_request(
        self,
        keyword_group_size: int | None = None,
        include_raw: bool = False,
        category: int | None = None,
        property_name: str | None = None,
    ) -> BatchTrendRequest:
        return BatchTrendRequest(
            countries=self.read_countries(),
            keywords=self.read_keywords(),
            date_ranges=self.read_date_ranges(),
            category=category,
            property=property_name,
            keyword_group_size=keyword_group_size,
            include_raw=include_raw,
        )

    def read_keywords(self) -> list[str]:
        return self._read_lines(self.directory / self.settings.input_files.keywords_file)

    def read_countries(self) -> list[str]:
        countries: list[str] = []
        for line in self._read_lines(self.directory / self.settings.input_files.countries_file):
            code = line.split()[0].strip()
            if code:
                countries.append(code)
        return countries

    def read_date_ranges(self) -> list[DateRange]:
        date_ranges: list[DateRange] = []
        separator = self.settings.input_files.date_range_separator
        for line in self._read_lines(self.directory / self.settings.input_files.dates_file):
            start, found_separator, end = line.partition(separator)
            if not found_separator:
                parts = line.split()
                if len(parts) != 2:
                    raise ValueError(f"Invalid date range line: {line}")
                start, end = parts
            date_ranges.append(DateRange(start_date=start.strip(), end_date=end.strip()))
        return date_ranges

    def write_available_countries(self, countries: list[CountryOption]) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        output_path = self.directory / self.settings.input_files.available_countries_file
        separator = self.settings.input_files.country_output_separator
        with output_path.open("w", encoding="utf-8") as file:
            for country in countries:
                file.write(f"{country.code}{separator}{country.name}\n")
        return output_path

    def ensure_sample_files(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        self._write_if_missing(
            self.directory / self.settings.input_files.keywords_file,
            ["happiness", "joy"],
        )
        self._write_if_missing(
            self.directory / self.settings.input_files.countries_file,
            ["JP", "US"],
        )
        self._write_if_missing(
            self.directory / self.settings.input_files.dates_file,
            ["2020-01-01:2021-01-01", "2021-01-01:2022-01-01"],
        )

    def _read_lines(self, path: Path) -> list[str]:
        lines: list[str] = []
        comment_prefix = self.settings.input_files.comment_prefix
        with path.open("r", encoding="utf-8") as file:
            for raw_line in file:
                line = raw_line.strip()
                if not line or line.startswith(comment_prefix):
                    continue
                if comment_prefix in line:
                    line = line.split(comment_prefix, 1)[0].strip()
                if line:
                    lines.append(line)
        return lines

    def _write_if_missing(self, path: Path, lines: list[str]) -> None:
        if path.exists():
            return
        with path.open("w", encoding="utf-8") as file:
            for line in lines:
                file.write(f"{line}\n")
