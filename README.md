# TMview Live Data Bridge

Serverless API (AWS Lambda + API Gateway HTTP API) that serves live trademark search results from
[TMview](https://www.tmdn.org/tmview/) through a rotating proxy pool.

## Endpoints

| Method | Path | Description |
| --- | --- | --- |
| GET | `/search?q=<term>&page=<n>` | Live TMview search, 30 rows per page, `page` defaults to 1 |
| GET | `/health` | `{"status":"ok","egress_ip":"..."}` — IP-echo call through the same proxy path |

Live base URL: `https://21f9vjlnyl.execute-api.ap-south-1.amazonaws.com`

## How it works

1. Each incoming request picks a random proxy from `PROXY_LIST`.
2. With that one session: IP-echo call (gives `egress_ip`), then the TMview search POST; the GET of the TMview page to
   pick up session cookies is only done on the retry (`PRIME_SESSION=on_retry`).
3. A non-JSON response is treated as a block (TMview's WAF answers `200` with an HTML
   "Request Rejected" page), and the request is retried once on a different proxy.
4. Upstream failures return `502` with a reason; no data is ever cached or invented.

## Configuration

All settings are environment variables (see `.env.example`). `PROXY_LIST` holds credentials and
is set only in the Lambda configuration, never committed.

| Variable | Default | Purpose |
| --- | --- | --- |
| `PROXY_LIST` | — | Comma-separated `http://user:pass@host:port` proxies |
| `REQUEST_DELAY_SECONDS` | `1.0` | Pause between priming and search, and between retries |
| `MAX_ATTEMPTS` | `2` | Proxies tried per request |
| `PRIME_SESSION` | `on_retry` | `never` / `on_retry` / `always`: GET the TMview page first to collect cookies |
| `PAGE_SIZE` | `30` | Rows per page (matches the TMview UI) |
| `IP_ECHO_URL` | ipify | IP-echo service |

## Run locally

```powershell
pip install -r requirements.txt
$env:PROXY_LIST = "http://user:pass@host:port"
python local_test.py /health
python local_test.py /search q=nike page=2
```

## Deploy

1. `./build.ps1` → `function.zip` (Linux wheels for Python 3.12).
2. Lambda: Python 3.12, handler `handler.lambda_handler`, timeout 30 s, 256 MB,
   reserved concurrency 2, environment variables from `.env.example`.
3. API Gateway HTTP API: routes `GET /search`, `GET /health` → Lambda, `$default` stage,
   throttling 2 req/s (burst 5).

## Politeness

- One TMview search (plus at most one priming GET) per API call, with a delay in between.
- At most `MAX_ATTEMPTS` tries per call; no retry storms.
- Reserved concurrency and API Gateway throttling cap the load anyone can push through this API.
- No personal data stored; nothing is persisted at all.
