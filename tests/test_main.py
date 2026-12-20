import logging

import pytest

import main
from kbsync.store import RemoteDoc, UploadReport
from kbsync.zendesk import FetchResult

STORE = "fileSearchStores/kb"


def article(article_id: int, title: str = "Title") -> dict:
    return {
        "id": article_id,
        "title": title,
        "html_url": f"https://support.example.com/hc/en-us/articles/{article_id}-{title}",
        "body": f"<p>Body of {article_id} with a few words.</p>",
    }


def fetcher(articles, complete=True):
    calls = []

    def fetch(*, max_articles=None):
        calls.append(max_articles)
        return FetchResult(articles, complete, [] if complete else [2])

    fetch.calls = calls
    return fetch


class FakeSearch:
    """In-memory stand-in for kbsync.store.FileSearch."""

    def __init__(self, docs=(), store=STORE, fail_ids=()):
        self.docs = list(docs)
        self.store = store
        self.fail_ids = set(fail_ids)
        self.created = False
        self.uploaded = []
        self.deleted = []

    def find_or_create_store(self, create=True):
        if self.store is None and create:
            self.store, self.created = STORE, True
        return self.store

    def list_documents(self, store):
        return list(self.docs)

    def upload_many(self, store, articles, labels=None):
        report = UploadReport()
        for a in articles:
            if a.article_id in self.fail_ids:
                report.failed.append((a, RuntimeError("boom")))
            else:
                self.uploaded.append(a)
                report.uploaded.append((a, f"{store}/documents/new-{a.article_id}"))
                report.chunks_estimated += 1
        return report

    def delete_document(self, name):
        self.deleted.append(name)


def remote_docs(*article_ids):
    return [RemoteDoc(name=f"{STORE}/documents/d{i}", display_name=f"{i}-title.md",
                      article_id=str(i), content_hash="stale", article_url=None,
                      update_time=None) for i in article_ids]


def config(**overrides):
    values = {"max_articles": None, "force_ids": frozenset(), "run_source": "local"}
    values.update(overrides)
    return main.Config(**values)


def summary(caplog) -> str:
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("SUMMARY ")]
    assert len(lines) == 1, lines
    return lines[0]


def test_first_run_uploads_every_article_and_logs_the_summary(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    search = FakeSearch()

    code = main.run(config(run_source="github"), search, fetcher([article(1), article(2)]),
                    out_dir=tmp_path)

    assert code == 0
    assert sorted(a.article_id for a in search.uploaded) == ["1", "2"]
    line = summary(caplog)
    assert line.startswith(
        "SUMMARY source=github fetched=2 added=2 updated=0 skipped=0 deleted=0 "
        "dedup_removed=0 failed=0 files_uploaded=2 chunks_estimated=2 duration_s="
    )


def test_a_failed_upload_fails_the_run(tmp_path, caplog):
    caplog.set_level(logging.INFO)

    code = main.run(config(), FakeSearch(fail_ids={"2"}),
                    fetcher([article(1), article(2)]), out_dir=tmp_path)

    assert code == 1
    assert " added=1 " in summary(caplog) and " failed=1 " in summary(caplog)


def test_an_incomplete_fetch_fails_the_run_and_deletes_nothing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    search = FakeSearch(docs=remote_docs(1, 9))

    code = main.run(config(), search, fetcher([article(1)], complete=False), out_dir=tmp_path)

    assert code == 1
    assert search.deleted == [f"{STORE}/documents/d1"]  # only the replaced old version
    assert " deleted=0 " in summary(caplog)


def test_an_incomplete_fetch_fails_even_a_limited_run(tmp_path, caplog):
    caplog.set_level(logging.INFO)

    code = main.run(config(max_articles=1), FakeSearch(), fetcher([article(1)], complete=False),
                    out_dir=tmp_path)

    assert code == 1


def test_fetching_under_90_percent_of_the_store_fails_the_run(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    search = FakeSearch(docs=remote_docs(*range(1, 11)))

    code = main.run(config(), search, fetcher([article(1)]), out_dir=tmp_path)

    assert code == 1
    assert " deleted=0 " in summary(caplog)


def test_a_limited_run_skips_deletion_without_failing(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    search = FakeSearch(docs=remote_docs(*range(1, 11)))
    fetch = fetcher([article(1)])

    code = main.run(config(max_articles=1), search, fetch, out_dir=tmp_path)

    assert code == 0
    assert fetch.calls == [1]
    assert " deleted=0 " in summary(caplog)


def test_dry_run_on_a_missing_store_writes_nothing_and_plans_everything_added(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    search = FakeSearch(store=None)

    code = main.run(config(), search, fetcher([article(1), article(2)]),
                    out_dir=tmp_path, dry_run=True)

    assert code == 0
    assert not search.created and search.uploaded == [] and search.deleted == []
    messages = [r.getMessage() for r in caplog.records]
    assert "plan: added=2 updated=0 skipped=0 dedup_removed=0 deleted=0" in messages


def test_dry_run_exits_0_even_if_a_deletion_guard_would_trip(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    search = FakeSearch(docs=remote_docs(*range(1, 11)))

    code = main.run(config(), search, fetcher([article(1)]), out_dir=tmp_path, dry_run=True)

    assert code == 0
    assert search.uploaded == [] and search.deleted == []
    assert any(r.getMessage().startswith("deletion would be skipped: fetched 1 < 90% of 10")
               for r in caplog.records)


def test_config_reads_the_optional_settings():
    cfg = main.load_config({"GEMINI_API_KEY": "k", "MAX_ARTICLES": "20",
                            "FORCE_UPDATE_IDS": "1, 2,", "RUN_SOURCE": "railway"})

    assert cfg == main.Config(max_articles=20, force_ids={"1", "2"}, run_source="railway")


def test_config_defaults():
    cfg = main.load_config({"GEMINI_API_KEY": "k", "MAX_ARTICLES": "", "RUN_SOURCE": ""})

    assert cfg == main.Config(max_articles=None, force_ids=set(), run_source="local")


@pytest.mark.parametrize("env", [
    {},
    {"GEMINI_API_KEY": ""},
    {"GEMINI_API_KEY": "k", "MAX_ARTICLES": "ten"},
    {"GEMINI_API_KEY": "k", "MAX_ARTICLES": "0"},
    {"GEMINI_API_KEY": "k", "MAX_ARTICLES": "-5"},
    {"GEMINI_API_KEY": "k", "MAX_ARTICLES": "\u00b2"},
])
def test_bad_config_is_rejected(env):
    with pytest.raises(main.ConfigError):
        main.load_config(env)


def test_missing_api_key_exits_2(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # no .env to load
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(main, "setup_logging", lambda: None)  # keep pytest's log handlers

    assert main.main([]) == 2


def test_dry_run_with_an_incomplete_fetch_exits_1(tmp_path, caplog):
    caplog.set_level(logging.INFO)

    code = main.run(config(), FakeSearch(), fetcher([article(1)], complete=False),
                    out_dir=tmp_path, dry_run=True)

    assert code == 1
