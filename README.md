# Google Trend Spider

Google Trend Spider is a uv-managed crawler service for Google Trends. It uses the Google Trends JSON endpoints directly: first `explore` is requested to get widgets and tokens, then the time-series widget API is requested to fetch range data.

## Install

```powershell
uv sync
```

## Run API

Edit `config/config.yaml` first and point `storage.cache.url` and `storage.database.url` to your Redis and MySQL instances.

```powershell
uv run google-trend-api --config config/config.yaml
```

Health check:

```powershell
curl http://127.0.0.1:8000/health
```

Fetch interest over time:

```powershell
curl -X POST "http://127.0.0.1:8000/api/v1/trends/interest-over-time" `
  -H "Content-Type: application/json" `
  -d '{"country":"JP","keywords":["happiness"],"start_date":"2020-01-01","end_date":"2026-01-01"}'
```

Batch crawl interest over time:

```powershell
curl -X POST "http://127.0.0.1:8000/api/v1/trends/batch/interest-over-time" `
  -H "Content-Type: application/json" `
  -d '{"countries":["JP","US"],"keywords":["happiness","joy","sadness"],"date_ranges":[{"start_date":"2020-01-01","end_date":"2021-01-01"},{"start_date":"2021-01-01","end_date":"2022-01-01"}],"keyword_group_size":2}'
```

## Run CLI

```powershell
uv run google-trend-fetch --config config/config.yaml --country JP --keyword happiness --start-date 2020-01-01 --end-date 2026-01-01 --write
```

Batch CLI:

```powershell
uv run google-trend-fetch --config config/config.yaml `
  --country JP --country US `
  --keyword happiness --keyword joy --keyword sadness `
  --date-range 2020-01-01:2021-01-01 `
  --date-range 2021-01-01:2022-01-01 `
  --keyword-group-size 2
```

File-driven batch crawl:

```powershell
uv run google-trend-fetch --config config/config.yaml --from-input-files --keyword-group-size 1
```

The input directory is configured under `input_files.directory` and defaults to `inputs/`:

```text
inputs/
  keywords.txt
  countries.txt
  dates.txt
  available_countries.txt
```

Each file is read line by line. Blank lines and lines starting with `#` are ignored.

`keywords.txt`:

```text
happiness
joy
```

`countries.txt`:

```text
JP
US
```

`dates.txt`:

```text
2020-01-01:2021-01-01
2021-01-01:2022-01-01
```

Discover available Google Trends countries and write them to `inputs/available_countries.txt`:

```powershell
uv run google-trend-fetch --config config/config.yaml --discover-countries
```

You can copy country codes from `available_countries.txt` into `countries.txt`. Lines like `JP<TAB>日本` are accepted because the reader uses the first column as the country code.

The CLI and API use the same storage pipeline:

1. Read the query result from Redis.
2. Redis has a state key for each query: `success_with_data`, `success_empty`, or `failed`.
3. `success_with_data` returns cached data; `success_empty` returns an empty result without requesting Google again.
4. `failed` is treated as retryable, so the crawler requests Google again.
5. If Redis has no reusable result, read the same query from MySQL.
6. If MySQL has `success_with_data` or `success_empty`, backfill Redis and return without requesting Google.
7. If both Redis and MySQL miss, acquire a Redis lock for this query.
8. Only the lock owner requests Google Trends, saves parsed rows to MySQL, then writes Redis.
9. Concurrent duplicate requests wait for Redis/MySQL to be filled instead of hitting Google again.

Redis keys:

```text
google_trends:result:<query_hash>
google_trends:state:<query_hash>
google_trends:lock:<query_hash>
```

MySQL stores parsed relational rows, not raw Google JSON. `trend_queries` stores query status and metadata:

```text
query_hash, country, keyword_group, category, property,
status, point_count, last_error, created_at, updated_at
```

`trend_points` stores one row per timestamp and keyword:

```text
query_hash, timestamp, date_label, keyword, value,
formatted_value, is_partial, created_at, updated_at
```

The unique key is `(query_hash, timestamp, keyword)`, so repeated saves update the same parsed data row. Existing databases created by older versions need a migration or a table rebuild because the old JSON payload columns were removed.

## Configuration

All operational values are managed in `config/config.yaml`, including endpoints, headers, retry policy, query defaults, API route paths, server host/port, output paths, Redis cache keys, lock TTL, duplicate wait policy, MySQL URL, and table names.

The service can create the MySQL tables automatically when `storage.database.create_tables_on_startup` is `true`.

Cookie handling is also configured in YAML. By default, the client performs a warmup request to `/trends/explore` and lets `httpx` maintain returned cookies automatically. If Google starts returning expired-cookie, rate-limit, or HTML verification responses, the client can clear the session, re-apply manual cookies, warm up again, and retry.

Manual replacement example:

```yaml
google_trends:
  cookies:
    enabled: true
    raw_cookie: "NID=your-nid-value; CONSENT=YES+"
    values:
      SOCS: your-socs-value
    clear_session_on_refresh: true
    refresh_on_status_codes:
      - 401
      - 403
      - 429
    refresh_on_html_response: true
    max_refreshes_per_request: 1
```

`raw_cookie` is useful when pasting a browser cookie header directly. `values` is useful when managing individual cookie names. Values in `values` override the same names parsed from `raw_cookie`.

Batch crawler settings live under `crawler`:

```yaml
crawler:
  queue_max_size: 100
  worker_count: 5
  max_requeue_attempts: 3
  requeue_backoff_seconds: 2
  keyword_group_size: 1
```

The batch crawler expands requests as `countries x keyword groups x date_ranges`. `keyword_group_size: 1` crawls every keyword independently; `2` crawls every two-keyword combination; a value greater than or equal to the keyword count crawls all keywords together. Each expanded query is a queue task with states from `crawler.statuses`: queued, running, retrying, succeeded, and failed.

The API also exposes country discovery:

```powershell
curl http://127.0.0.1:8000/api/v1/trends/countries/discover
```

## Project Structure

```text
config/
  config.yaml
src/google_trend_spider/
  api.py
  cache.py
  cli.py
  config.py
  crawler.py
  database.py
  google_client.py
  input_files.py
  models.py
  query_identity.py
  service.py
tests/
  test_crawler.py
  test_google_client.py
  test_input_files.py
  test_service.py
```
