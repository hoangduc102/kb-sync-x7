import requests

from kbsync.zendesk import fetch_articles

BASE = "https://help.example.com"


def page_url(n: int) -> str:
    return f"{BASE}/api/v2/help_center/en-us/articles.json?page={n}&per_page=100"


FIRST_URL = f"{BASE}/api/v2/help_center/en-us/articles.json?per_page=100"


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")


class FakeSession:
    """Serves queued responses per URL; an Exception in the queue is raised."""

    def __init__(self, routes: dict[str, list]):
        self.routes = {url: list(responses) for url, responses in routes.items()}
        self.calls: list[str] = []

    def get(self, url: str, timeout: float):
        self.calls.append(url)
        outcome = self.routes[url].pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def article(i: int, draft: bool = False) -> dict:
    return {"id": i, "title": f"A{i}", "html_url": f"{BASE}/a/{i}", "body": "", "draft": draft}


def page(n: int, count: int, articles: list[dict]) -> FakeResponse:
    return FakeResponse(
        200,
        {
            "articles": articles,
            "page": n,
            "page_count": count,
            "next_page": page_url(n + 1) if n < count else None,
        },
    )


def fetch(session, **kwargs):
    return fetch_articles(session=session, base_url=BASE, sleep=lambda s: None, **kwargs)


def test_follows_next_page_and_skips_drafts():
    session = FakeSession(
        {
            FIRST_URL: [page(1, 2, [article(1), article(2, draft=True)])],
            page_url(2): [page(2, 2, [article(3)])],
        }
    )

    articles, complete, failed = fetch(session)

    assert [a["id"] for a in articles] == [1, 3]
    assert complete is True
    assert failed == []


def test_retries_a_page_after_transient_errors_with_backoff():
    session = FakeSession(
        {
            FIRST_URL: [
                FakeResponse(503),
                requests.ConnectionError("reset"),
                page(1, 1, [article(1)]),
            ],
        }
    )
    waits: list[float] = []

    articles, complete, failed = fetch_articles(
        session=session, base_url=BASE, sleep=waits.append
    )

    assert [a["id"] for a in articles] == [1]
    assert complete is True
    assert len(session.calls) == 3
    assert waits == [1, 2]


def test_page_that_keeps_failing_is_skipped_and_fetch_marked_incomplete(caplog):
    session = FakeSession(
        {
            FIRST_URL: [page(1, 3, [article(1)])],
            page_url(2): [FakeResponse(500)] * 4,
            page_url(3): [page(3, 3, [article(3)])],
        }
    )

    articles, complete, failed = fetch(session)

    assert [a["id"] for a in articles] == [1, 3]
    assert complete is False
    assert failed == [2]
    assert "fetch incomplete: page 2/3 failed" in caplog.text


def test_first_page_failing_returns_nothing_and_incomplete():
    session = FakeSession({FIRST_URL: [FakeResponse(500)] * 4})

    articles, complete, failed = fetch(session)

    assert articles == []
    assert complete is False
    assert failed == [1]


def test_max_articles_truncates_and_stops_paging():
    session = FakeSession(
        {
            FIRST_URL: [page(1, 2, [article(1), article(2, draft=True), article(3), article(4)])],
            page_url(2): [page(2, 2, [article(5)])],
        }
    )

    articles, complete, failed = fetch(session, max_articles=2)

    assert [a["id"] for a in articles] == [1, 3]
    assert complete is True
    assert session.calls == [FIRST_URL]


def test_client_errors_other_than_429_are_not_retried():
    session = FakeSession(
        {
            FIRST_URL: [page(1, 2, [article(1)])],
            page_url(2): [FakeResponse(404)],
        }
    )

    articles, complete, failed = fetch(session)

    assert [a["id"] for a in articles] == [1]
    assert complete is False
    assert failed == [2]
    assert session.calls.count(page_url(2)) == 1


def test_rate_limit_is_retried():
    session = FakeSession({FIRST_URL: [FakeResponse(429), page(1, 1, [article(1)])]})

    articles, complete, _ = fetch(session)

    assert [a["id"] for a in articles] == [1]
    assert complete is True
