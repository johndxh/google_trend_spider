from pathlib import Path

from google_trend_spider.config import load_settings
from google_trend_spider.input_files import InputFileReader
from google_trend_spider.models import CountryOption


def test_input_file_reader_builds_batch_request(tmp_path: Path):
    settings = load_settings("config/config.yaml")
    settings.input_files.directory = str(tmp_path)
    (tmp_path / settings.input_files.keywords_file).write_text(
        "# comment\nhappiness\njoy\n",
        encoding="utf-8",
    )
    (tmp_path / settings.input_files.countries_file).write_text(
        "JP\tJapan\nUS # United States\n",
        encoding="utf-8",
    )
    (tmp_path / settings.input_files.dates_file).write_text(
        "2020-01-01:2021-01-01\n2021-01-01 2022-01-01\n",
        encoding="utf-8",
    )
    reader = InputFileReader(settings)

    request = reader.build_batch_request(keyword_group_size=1)

    assert request.countries == ["JP", "US"]
    assert request.keywords == ["happiness", "joy"]
    assert len(request.date_ranges) == 2


def test_input_file_reader_writes_available_countries(tmp_path: Path):
    settings = load_settings("config/config.yaml")
    settings.input_files.directory = str(tmp_path)
    reader = InputFileReader(settings)

    output_path = reader.write_available_countries(
        [CountryOption(code="JP", name="Japan"), CountryOption(code="US", name="United States")]
    )

    assert output_path.read_text(encoding="utf-8") == "JP\tJapan\nUS\tUnited States\n"
