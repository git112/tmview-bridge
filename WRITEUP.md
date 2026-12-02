# TMview Live Data Bridge — Write-up

**Live:** `https://21f9vjlnyl.execute-api.ap-south-1.amazonaws.com/search?q=nike&page=1` ·
`https://21f9vjlnyl.execute-api.ap-south-1.amazonaws.com/health` · **Code:** https://github.com/git112/tmview-bridge

## a. Finding the data endpoint

A plain GET of `https://www.tmdn.org/tmview/` returns only the single-page-app shell. In Chrome
DevTools → Network → Fetch/XHR, a search for `nike` fires one data call (plus filter-facet calls
like `/api/search/filter/offices` that the results grid does not need):

```
POST https://www.tmdn.org/tmview/api/search/results?translate=true
Content-Type: application/json; charset=utf-8
Accept: application/json
Referer: https://www.tmdn.org/tmview/      Origin: https://www.tmdn.org
User-Agent: <desktop Chrome UA>
Body: {"page":"1","pageSize":"30","criteria":"C","basicSearch":"nike","newPage":true,
       "fields":["ST13","tmName","tmOffice","applicationNumber","applicationDate",
                 "tradeMarkStatus","niceClass","applicantName"]}
```

Response: `{"tradeMarks":[…30 items…], "page":1, "totalPages":533, "totalResults":15989}`.
Each item has `ST13`, `tmName`, `tmOffice`, `applicationNumber`, `applicationDate`
(ISO datetime), `tradeMarkStatus`, `niceClass[]`, `applicantName[]`. Pagination changes only
`"page"`. No login, token or auth header. The browser also carries F5 BIG-IP `TS01…` cookies
and a `session_id` cookie; `translate=true` gives readable statuses ("Registered", "Ended").
My server sends exactly this request, trimming `fields` to what the output needs.

## b. What broke first and how I fixed it

1. **Rejected with a 200.** A bare POST (curl defaults, no browser headers) came back
   `HTTP 200` with an HTML page: *"Request Rejected … Your support ID is …"* — the F5 WAF.
   A status-code check would have passed this as success, so the code treats any
   non-`application/json` response as a block and retries on another proxy.
2. **Headers vs. cookies.** Adding a browser `User-Agent`, `Referer` and `Origin` was enough —
   tested with cookie priming off, the search returned real JSON. So the server does **not**
   pre-load the page by default; it only GETs `/tmview/` to collect the `TS…` cookies on the
   retry after a rejection (`PRIME_SESSION=on_retry`). Halves the load on TMview while keeping
   a fallback if F5 tightens.
3. **Direct from AWS doesn't work.** From Lambda without a proxy, TMview never answered
   (connect/read timed out at 15 s) — see (c).
4. **Shape fixes.** `applicationDate` trimmed to `YYYY-MM-DD`; `applicantName` is a list
   (sometimes with local-script names) and is joined; `source_url` built from ST13.
5. **Slow first call.** One proxy hung and the first `/health` took 45 s at a 20 s timeout;
   dropped to 8 s so two attempts fit inside API Gateway's 30 s limit.

## c. Proxy

**Webshare** (free tier, 10 shared proxies, HTTP auth). Chosen because it is quick to get, has
real per-proxy credentials, and its exits are not AWS IPs. **Rotation:** every API call
shuffles the pool and takes one proxy; that same `requests.Session` makes the IP-echo call
(ipify) and the TMview call, so the returned `egress_ip` is the IP TMview actually saw. On
failure/rejection: wait 1 s, retry once on a different proxy (`MAX_ATTEMPTS=2`).

**Evidence** (2 Dec 2026):

| Path | Exit IP | Owner (ipinfo) | TMview result |
| --- | --- | --- | --- |
| Lambda direct, no proxy (one-off probe function, deleted after) | 13.233.6.180 | AS16509 Amazon, Mumbai | timed out, no response |
| Lambda via proxy (`/search?q=nike&page=1`) | 104.164.49.38 | Webshare pool | 200, 15 989 results, 30 rows, ~5 s |
| `/health` ×3 | 23.26.71.145 → 104.239.107.47 → 198.23.243.226 | Webshare pool (e.g. AS18779) | — |

## d. Deployment and secrets

AWS Lambda (Python 3.12, one dependency: `requests`) behind an API Gateway **HTTP API** in
`ap-south-1`, routes `GET /search` and `GET /health`, `$default` stage with throttling
2 req/s, burst 5. `deploy.ps1` is idempotent (creates or updates role, function, API).
**Secrets:** the proxy list only exists in a git-ignored local `.env` and in the Lambda's
environment variables (encrypted at rest with KMS); `deploy.ps1` writes them to a temp file
for the CLI and deletes it in a `finally`. The repo has `.env.example` with placeholders only.
Least-privilege role: only `AWSLambdaBasicExecutionRole` (CloudWatch logs).

## e. Limitations / what I'd do with more time

- **Speed:** each call costs 2–5 s (IP echo + search through a proxy). Live-per-request is
  the requirement, so no cache; I'd run the IP echo in parallel with the search.
- **Reserved concurrency** couldn't be set — new AWS accounts have a 10-execution quota.
  API Gateway throttling is the cap for now; I'd request the quota increase and set 2.
- **Proxies:** 10 shared datacenter IPs. With more time: a residential pool, health-tracking
  that benches failing proxies, and backoff on 429.
- **Secrets Manager** instead of env vars (with cached read at cold start).
- **No automated tests** yet: I'd add unit tests for `to_row`/routing with a recorded fixture
  and a CloudWatch alarm on 5xx. Only `q`/`page` supported (no office/class filters);
  `pageSize` fixed at 30.
- **`source_url`** follows the brief's format (`/tmdsview-cdc/trademark/data/<ST13>`), but in a
  browser that URL now lands on the EUIPN home page, not the record. TMview's own detail view
  (`https://www.tmdn.org/tmview/#/tmview/detail/<ST13>`) works for some offices (ES, FR records
  opened and matched our status, number and date) but shows "Error loading data" for others
  (CR, DE). I kept the brief's format; the template is config (`SOURCE_URL_TEMPLATE`), so it can
  be switched to the detail view without a code change.
- **Validation:** live page 1 for `nike` matched the TMview UI's own response exactly — same
  15 989 total, same 30 ST13s in the same order, 0 field mismatches; spot-checked ES and FR
  records against their TMview detail pages (status, application number, date all match).
- **Gentleness during development:** ~10 TMview searches in total, with 5–10 s gaps.
