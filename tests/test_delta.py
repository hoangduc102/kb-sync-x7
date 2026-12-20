import logging
from datetime import datetime, timezone
from pathlib import Path

from kbsync.delta import execute_plan, log_plan, parse_force_ids, plan_delta
from kbsync.markdown import LocalArticle
from kbsync.store import RemoteDoc, UploadReport

STORE = "fileSearchStores/test-store"


def local(article_id: str, content_hash: str = "h1") -> LocalArticle:
    return LocalArticle(
        article_id=article_id,
        url=f"https://example.com/articles/{article_id}",
        content_hash=content_hash,
        path=Path(f"{article_id}-title.md"),
    )


def remote(article_id: str, content_hash: str = "h1", doc: str | None = None,
           day: int = 1) -> RemoteDoc:
    return RemoteDoc(
        name=f"{STORE}/documents/{doc or 'doc-' + article_id}",
        display_name=f"{article_id}-title.md",
        article_id=article_id,
        content_hash=content_hash,
        article_url=f"https://example.com/articles/{article_id}",
        update_time=datetime(2026, 12, day, tzinfo=timezone.utc),
    )


def test_empty_store_adds_everything_without_error():
    articles = [local("1"), local("2")]

    plan = plan_delta(articles, [], fetch_complete=True, limited=False)

    assert plan.added == articles
    assert plan.updated == [] and plan.skipped == []
    assert plan.orphan_deletes == [] and plan.dedupe_deletes == []
    assert not plan.guard_error


def test_unchanged_article_is_skipped_and_changed_one_replaces_its_doc():
    same, changed = local("1", "h1"), local("2", "new")
    old = remote("2", "old")

    plan = plan_delta([same, changed], [remote("1", "h1"), old],
                      fetch_complete=True, limited=False)

    assert plan.skipped == [same]
    assert plan.added == []
    assert [(u.article, u.old_doc) for u in plan.updated] == [(changed, old)]
    assert plan.dedupe_deletes == [] and plan.orphan_deletes == []


def test_duplicates_keep_the_doc_whose_hash_matches():
    article = local("1", "h1")
    match = remote("1", "h1", doc="match", day=1)
    stale = remote("1", "old", doc="stale", day=5)

    plan = plan_delta([article], [stale, match], fetch_complete=True, limited=False)

    assert plan.skipped == [article]
    assert plan.updated == []
    assert plan.dedupe_deletes == [stale]


def test_duplicates_without_a_match_keep_the_newest_and_replace_it():
    article = local("1", "new")
    older = remote("1", "a", doc="older", day=1)
    newest = remote("1", "b", doc="newest", day=9)
    middle = remote("1", "c", doc="middle", day=4)

    plan = plan_delta([article], [older, newest, middle],
                      fetch_complete=True, limited=False)

    assert [(u.article, u.old_doc) for u in plan.updated] == [(article, newest)]
    assert sorted(d.name for d in plan.dedupe_deletes) == sorted([older.name, middle.name])


def test_duplicate_cleanup_runs_in_a_limited_run():
    article = local("1", "h1")
    match, extra = remote("1", "h1", doc="a"), remote("1", "h1", doc="b", day=2)

    plan = plan_delta([article], [match, extra, remote("2")],
                      fetch_complete=True, limited=True)

    assert plan.skipped == [article]
    assert len(plan.dedupe_deletes) == 1
    assert plan.orphan_deletes == []


def store_of(n: int) -> list[RemoteDoc]:
    return [remote(str(i)) for i in range(1, n + 1)]


def test_orphans_are_deleted_when_the_fetch_covers_the_store():
    docs = store_of(10)

    plan = plan_delta([local(str(i)) for i in range(1, 10)], docs,
                      fetch_complete=True, limited=False)

    assert plan.orphan_deletes == [docs[9]]
    assert plan.deletion_skipped is None
    assert not plan.guard_error


def test_fetching_under_90_percent_of_the_store_blocks_deletion():
    plan = plan_delta([local(str(i)) for i in range(1, 9)], store_of(10),
                      fetch_complete=True, limited=False)

    assert plan.orphan_deletes == []
    assert plan.guard_error
    assert plan.deletion_skipped == "fetched 8 < 90% of 10"


def test_limited_run_deletes_nothing_and_is_not_an_error():
    plan = plan_delta([local(str(i)) for i in range(1, 21)], store_of(399),
                      fetch_complete=True, limited=True)

    assert len(plan.skipped) == 20
    assert plan.orphan_deletes == [] and plan.dedupe_deletes == []
    assert plan.deletion_skipped == "limited run"
    assert not plan.guard_error


def test_incomplete_fetch_blocks_deletion_with_an_error():
    plan = plan_delta([local(str(i)) for i in range(1, 10)], store_of(10),
                      fetch_complete=False, limited=False)

    assert plan.orphan_deletes == []
    assert plan.guard_error
    assert plan.deletion_skipped == "fetch incomplete"


def test_docs_without_an_article_id_are_left_alone():
    foreign = RemoteDoc(name=f"{STORE}/documents/manual", display_name="notes.md",
                        article_id=None, content_hash=None, article_url=None,
                        update_time=None)

    plan = plan_delta([local("1")], [remote("1"), foreign],
                      fetch_complete=True, limited=False)

    assert plan.orphan_deletes == []
    assert not plan.guard_error
    assert plan.warnings == ["1 document(s) without article_id metadata left in place"]


def test_fetching_exactly_90_percent_allows_deletion():
    docs = store_of(70)

    plan = plan_delta([local(str(i)) for i in range(1, 64)], docs,
                      fetch_complete=True, limited=False)

    assert not plan.guard_error
    assert len(plan.orphan_deletes) == 7


def test_forced_id_with_a_matching_hash_goes_through_updated():
    article = local("1", "h1")
    doc = remote("1", "h1")

    plan = plan_delta([article], [doc], fetch_complete=True, limited=False,
                      force_ids={"1"})

    assert plan.skipped == []
    assert [(u.article, u.old_doc) for u in plan.updated] == [(article, doc)]


def test_forced_ids_not_in_the_store_are_added_and_unfetched_ones_warn():
    article = local("1")

    plan = plan_delta([article], [], fetch_complete=True, limited=False,
                      force_ids={"1", "999"})

    assert plan.added == [article]
    assert plan.warnings == ["FORCE_UPDATE_IDS: 999 not fetched"]


class FakeSearch:
    """Records upload/delete calls in order; listed ids or doc names fail."""

    def __init__(self, fail_uploads=(), fail_deletes=()):
        self.fail_uploads, self.fail_deletes = set(fail_uploads), set(fail_deletes)
        self.calls: list[tuple[str, str]] = []

    def upload_many(self, store, articles, labels=None):
        report = UploadReport()
        for article in articles:
            self.calls.append(("upload", article.article_id))
            if article.article_id in self.fail_uploads:
                report.failed.append((article, RuntimeError("boom")))
            else:
                report.uploaded.append((article, f"{STORE}/documents/new-{article.article_id}"))
                report.chunks_estimated += 2
        return report

    def delete_document(self, name):
        self.calls.append(("delete", name))
        if name in self.fail_deletes:
            raise RuntimeError("boom")


def test_updated_article_is_uploaded_before_its_old_doc_is_deleted(caplog):
    caplog.set_level(logging.INFO)
    old = remote("2", "old")
    plan = plan_delta([local("1"), local("2", "new")], [remote("1"), old],
                      fetch_complete=True, limited=False)
    search = FakeSearch()

    result = execute_plan(plan, search, STORE)

    assert search.calls == [("upload", "2"), ("delete", old.name)]
    assert (result.updated, result.skipped, result.deleted, result.failed) == (1, 1, 0, 0)
    assert (result.files_uploaded, result.chunks_estimated) == (1, 2)
    assert ("INFO", "deleted 2 2-title.md (old version)") in logged(caplog)


def test_failed_upload_keeps_the_old_doc():
    plan = plan_delta([local("1", "new")], [remote("1", "old")],
                      fetch_complete=True, limited=False)
    search = FakeSearch(fail_uploads={"1"})

    result = execute_plan(plan, search, STORE)

    assert search.calls == [("upload", "1")]
    assert (result.updated, result.failed) == (0, 1)


def test_failed_upload_with_duplicates_keeps_the_newest_doc():
    older, newest = remote("1", "a", doc="older", day=1), remote("1", "b", doc="newest", day=9)
    plan = plan_delta([local("1", "new")], [older, newest],
                      fetch_complete=True, limited=False)
    search = FakeSearch(fail_uploads={"1"})

    result = execute_plan(plan, search, STORE)

    assert search.calls == [("upload", "1"), ("delete", older.name)]
    assert (result.updated, result.dedup_removed, result.failed) == (0, 1, 1)


def test_deletes_run_after_uploads_in_order_replaced_duplicate_orphan():
    replaced = remote("1", "old", doc="replaced")
    dupe_keep, dupe_extra = remote("2", doc="keep"), remote("2", "x", doc="extra")
    orphan = remote("9", doc="orphan")
    articles = [local("1", "new"), local("2"), local("3")]
    plan = plan_delta(articles, [replaced, dupe_keep, dupe_extra, orphan],
                      fetch_complete=True, limited=False)
    search = FakeSearch()

    result = execute_plan(plan, search, STORE)

    assert search.calls == [
        ("upload", "3"), ("upload", "1"),
        ("delete", replaced.name), ("delete", dupe_extra.name), ("delete", orphan.name),
    ]
    assert (result.added, result.updated, result.skipped) == (1, 1, 1)
    assert (result.dedup_removed, result.deleted, result.failed) == (1, 1, 0)


def test_failed_deletes_are_counted_and_the_run_carries_on():
    orphans = [remote("21"), remote("22")]
    plan = plan_delta([local(str(i)) for i in range(1, 21)], store_of(20) + orphans,
                      fetch_complete=True, limited=False)
    search = FakeSearch(fail_deletes={orphans[0].name})

    result = execute_plan(plan, search, STORE)

    assert search.calls == [("delete", orphans[0].name), ("delete", orphans[1].name)]
    assert (result.deleted, result.failed) == (1, 1)


def logged(caplog) -> list[tuple[str, str]]:
    return [(r.levelname, r.getMessage()) for r in caplog.records]


def test_dry_run_prints_the_plan_and_the_guard_result(caplog):
    caplog.set_level(logging.INFO)
    plan = plan_delta([local("1"), local("2", "new"), local("3")],
                      [remote("2", "old"), remote("3")] + [remote(str(i)) for i in range(4, 12)],
                      fetch_complete=True, limited=False, force_ids={"7"})

    log_plan(plan, dry_run=True)

    lines = logged(caplog)
    assert ("INFO", "would add 1 1-title.md") in lines
    assert ("INFO", "would update 2 2-title.md") in lines
    assert ("INFO", "would skip 3 3-title.md") in lines
    assert ("WARNING", "FORCE_UPDATE_IDS: 7 not fetched") in lines
    assert ("WARNING", "deletion would be skipped: fetched 3 < 90% of 10") in lines
    assert lines[-1] == ("INFO", "plan: added=1 updated=1 skipped=1 dedup_removed=0 deleted=0")


def test_limited_run_logs_skipped_deletion_as_info(caplog):
    caplog.set_level(logging.INFO)
    plan = plan_delta([local("1")], [remote("1"), remote("2")],
                      fetch_complete=True, limited=True)

    log_plan(plan, dry_run=False)

    assert logged(caplog) == [("INFO", "deletion skipped: limited run")]


def test_tripped_guard_is_logged_as_a_warning_in_a_real_run(caplog):
    plan = plan_delta([local("1")], store_of(5), fetch_complete=False, limited=False)

    log_plan(plan, dry_run=False)

    assert logged(caplog) == [("WARNING", "deletion skipped: fetch incomplete")]


def test_force_ids_are_read_from_a_comma_separated_value():
    assert parse_force_ids(" 123, 456,,789 ") == {"123", "456", "789"}
    assert parse_force_ids(None) == set()
