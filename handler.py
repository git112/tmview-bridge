import json
import os
import random
import time
from datetime import datetime, timezone

import requests

TMVIEW_HOME = "https://www.tmdn.org/tmview/"
SEARCH_URL = "https://www.tmdn.org/tmview/api/search/results?translate=true"
SOURCE_URL_TEMPLATE = os.environ.get(
    "SOURCE_URL_TEMPLATE", "https://www.tmdn.org/tmdsview-cdc/trademark/data/{st13}"
)
IP_ECHO_URL = os.environ.get("IP_ECHO_URL", "https://api.ipify.org?format=json")
PAGE_SIZE = int(os.environ.get("PAGE_SIZE", "30"))
DELAY = float(os.environ.get("REQUEST_DELAY_SECONDS", "1.0"))
MAX_ATTEMPTS = int(os.environ.get("MAX_ATTEMPTS", "2"))
PRIME_SESSION = os.environ.get("PRIME_SESSION", "on_retry").lower()
TIMEOUT = float(os.environ.get("HTTP_TIMEOUT_SECONDS", "20"))
MAX_QUERY_LEN = 100
USER_AGENT = os.environ.get(
    "USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
)
FIELDS = [
    "ST13",
    "tmName",
    "tmOffice",
    "applicationNumber",
    "applicationDate",
    "tradeMarkStatus",
    "niceClass",
    "applicantName",
]


class UpstreamError(Exception):
    pass


def proxy_pool():
    pool = [p.strip() for p in os.environ.get("PROXY_LIST", "").split(",") if p.strip()]
    if not pool:
        raise UpstreamError("no proxies configured (PROXY_LIST is empty)")
    return pool


def new_session(proxy):
    session = requests.Session()
    session.proxies = {"http": proxy, "https": proxy}
    session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en"})
    return session


def fetch_egress_ip(session):
    response = session.get(IP_ECHO_URL, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()["ip"]


def should_prime(attempt):
    return PRIME_SESSION == "always" or (PRIME_SESSION == "on_retry" and attempt > 0)


def fetch_tmview(session, query, page, prime=False):
    if prime:
        session.get(TMVIEW_HOME, timeout=TIMEOUT)
        time.sleep(DELAY)
    body = {
        "page": str(page),
        "pageSize": str(PAGE_SIZE),
        "criteria": "C",
        "basicSearch": query,
        "newPage": True,
        "fields": FIELDS,
    }
    response = session.post(
        SEARCH_URL,
        json=body,
        timeout=TIMEOUT,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "Origin": "https://www.tmdn.org",
            "Referer": TMVIEW_HOME,
        },
    )
    if "application/json" not in response.headers.get("Content-Type", ""):
        raise UpstreamError(
            f"TMview rejected the request (HTTP {response.status_code}, non-JSON body)"
        )
    response.raise_for_status()
    return response.json()


def to_row(tm):
    st13 = tm.get("ST13")
    applicants = tm.get("applicantName") or []
    date = tm.get("applicationDate") or ""
    return {
        "name": tm.get("tmName"),
        "office": tm.get("tmOffice"),
        "status": tm.get("tradeMarkStatus"),
        "application_number": tm.get("applicationNumber"),
        "nice_classes": tm.get("niceClass") or [],
        "applicant": ", ".join(applicants) if applicants else None,
        "application_date": date[:10] or None,
        "st13": st13,
        "source_url": SOURCE_URL_TEMPLATE.format(st13=st13) if st13 else None,
    }


def with_rotation(task):
    pool = proxy_pool()
    random.shuffle(pool)
    last_error = None
    for attempt, proxy in enumerate(pool[:MAX_ATTEMPTS]):
        if attempt:
            time.sleep(DELAY)
        try:
            return task(new_session(proxy), attempt)
        except (requests.RequestException, UpstreamError, ValueError, KeyError) as exc:
            last_error = exc
    raise UpstreamError(f"all proxy attempts failed: {last_error}")


def search(params):
    query = (params.get("q") or "").strip()
    if not query or len(query) > MAX_QUERY_LEN:
        return 400, {"error": f"q is required (1-{MAX_QUERY_LEN} characters)"}
    try:
        page = int(params.get("page") or 1)
    except ValueError:
        return 400, {"error": "page must be an integer"}
    if page < 1:
        return 400, {"error": "page must be >= 1"}

    def task(session, attempt):
        return fetch_egress_ip(session), fetch_tmview(session, query, page, should_prime(attempt))

    egress_ip, data = with_rotation(task)
    rows = [to_row(tm) for tm in data.get("tradeMarks") or []]
    return 200, {
        "query": query,
        "page": page,
        "total_results": data.get("totalResults", 0),
        "count": len(rows),
        "results": rows,
        "egress_ip": egress_ip,
        "fetched_live_at": datetime.now(timezone.utc).isoformat(),
    }


def health(_params):
    return 200, {"status": "ok", "egress_ip": with_rotation(lambda session, _attempt: fetch_egress_ip(session))}


ROUTES = {"/search": search, "/health": health}


def response(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"},
        "body": json.dumps(body, ensure_ascii=False),
    }


def lambda_handler(event, _context):
    path = (event.get("rawPath") or event.get("path") or "/").rstrip("/") or "/"
    params = event.get("queryStringParameters") or {}
    route = ROUTES.get(path)
    if route is None:
        return response(404, {"error": "not found", "routes": sorted(ROUTES)})
    try:
        return response(*route(params))
    except UpstreamError as exc:
        return response(502, {"error": "upstream fetch failed", "detail": str(exc)})
