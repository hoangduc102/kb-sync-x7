"""Fetch published articles from the Zendesk Help Center API."""

import logging
import time
from typing import Callable, NamedTuple

import requests

BASE_URL = "https://support.optisigns.com"
LOCALE = "en-us"
PER_PAGE = 100
RETRIES = 3  # extra attempts per page after the first one
BACKOFF_S = 1.0  # doubled after every failed attempt
TIMEOUT_S = 30

log = logging.getLogger(__name__)


class FetchResult(NamedTuple):
    articles: list[dict]
    fetch_complete: bool
    failed_pages: list[int]


def fetch_articles(
    *,
    max_articles: int | None = None,
    session: requests.Session | None = None,
    base_url: str = BASE_URL,
    sleep: Callable[[float], None] = time.sleep,
) -> FetchResult:
    """Fetch all non-draft `en-us` articles, following `next_page`.

    A page that still fails after retries is skipped: the fetch carries on with
    the next page (when the page count is known) and is marked incomplete.
    With `max_articles`, paging stops as soon as that many articles are in hand.
    """
    session = session or requests.Session()
    url: str | None = _page_url(base_url, None)
    page_no, page_count = 1, None
    articles: list[dict] = []
    failed_pages: list[int] = []
    while url:
        data = _get_page(session, url, sleep)
        if data is None:
            failed_pages.append(page_no)
            log.error("fetch incomplete: page %d/%s failed", page_no, page_count or "?")
            if page_count is None or page_no >= page_count:
                break
            page_no += 1
            url = _page_url(base_url, page_no)
            continue
        page_count = data.get("page_count") or page_count
        articles.extend(a for a in data["articles"] if not a.get("draft"))
        if max_articles is not None and len(articles) >= max_articles:
            articles = articles[:max_articles]
            break
        url = data.get("next_page")
        page_no += 1
    return FetchResult(articles, not failed_pages, failed_pages)


def _page_url(base_url: str, page_no: int | None) -> str:
    url = f"{base_url}/api/v2/help_center/{LOCALE}/articles.json"
    if page_no is None:
        return f"{url}?per_page={PER_PAGE}"
    return f"{url}?page={page_no}&per_page={PER_PAGE}"


def _get_page(
    session: requests.Session, url: str, sleep: Callable[[float], None]
) -> dict | None:
    """GET one page, retrying network errors, 429 and 5xx with backoff.

    Returns None when the page could not be fetched. Other 4xx responses are
    not retried: asking again will not change the answer.
    """
    for attempt in range(RETRIES + 1):
        if attempt:
            sleep(BACKOFF_S * 2 ** (attempt - 1))
        try:
            response = session.get(url, timeout=TIMEOUT_S)
            status = response.status_code
            if 400 <= status < 500 and status != 429:
                log.warning("zendesk request failed: HTTP %d, not retrying", status)
                return None
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            log.warning("zendesk request failed (attempt %d/%d): %s", attempt + 1, RETRIES + 1, exc)
    return None
