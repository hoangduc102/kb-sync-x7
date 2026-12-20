"""Delta sync: plan which articles to upload and which documents to delete,
then apply the plan in an order that never leaves an article missing.

`plan_delta` is pure; `execute_plan` does the uploads and deletes.
"""

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Collection, Protocol, Sequence

from kbsync.markdown import LocalArticle
from kbsync.store import RemoteDoc, UploadReport

# Orphan deletion needs the fetch to cover at least this share of the
# store's distinct article ids, so a half-empty fetch cannot wipe the store.
MIN_FETCH_PERCENT = 90

_OLDEST = datetime.min.replace(tzinfo=timezone.utc)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Update:
    """A changed article: upload it, then delete `old_doc` once that succeeded."""

    article: LocalArticle
    old_doc: RemoteDoc


@dataclass
class Plan:
    """What a run will do. `guard_error` covers the deletion guards only:
    an incomplete fetch in a limited run is reported as "limited run", so the
    caller must still fail the run on `fetch_complete=False` itself.
    """

    added: list[LocalArticle] = field(default_factory=list)
    updated: list[Update] = field(default_factory=list)
    skipped: list[LocalArticle] = field(default_factory=list)
    dedupe_deletes: list[RemoteDoc] = field(default_factory=list)
    orphan_deletes: list[RemoteDoc] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    deletion_skipped: str | None = None  # why orphans are kept, if they are
    guard_error: bool = False  # a deletion guard tripped: the run must fail


def parse_force_ids(value: str | None) -> set[str]:
    """Article ids from FORCE_UPDATE_IDS (comma-separated, blanks ignored)."""
    return {part.strip() for part in (value or "").split(",") if part.strip()}


def plan_delta(
    local: Sequence[LocalArticle],
    remote: Sequence[RemoteDoc],
    *,
    fetch_complete: bool,
    limited: bool,
    force_ids: Collection[str] = frozenset(),
) -> Plan:
    """Compare fetched articles with the store's documents.

    - No doc for the article: added. A doc with the same hash: skipped,
      unless the id is in `force_ids`. Otherwise: updated.
    - Several docs for an article in this run: keep the one whose hash
      matches, else the newest (which the update then replaces); the rest
      are duplicates to delete. This runs even in a limited run.
    - Docs of articles not fetched are orphans, deleted only if no guard
      trips: limited run (not an error), incomplete fetch, or fewer articles
      fetched than 90% of the store's distinct ids (both errors). An empty
      store skips the 90% check.
    - Docs without `article_id` metadata are never touched.
    """
    plan = Plan()
    by_id: dict[str, list[RemoteDoc]] = defaultdict(list)
    unmanaged = 0
    for doc in remote:
        if doc.article_id:
            by_id[doc.article_id].append(doc)
        else:
            unmanaged += 1
    if unmanaged:
        plan.warnings.append(f"{unmanaged} document(s) without article_id metadata left in place")

    for article in local:
        docs = by_id.get(article.article_id, [])
        if not docs:
            plan.added.append(article)
            continue
        matching = [d for d in docs if d.content_hash == article.content_hash]
        keep = matching[0] if matching else max(docs, key=_recency)
        plan.dedupe_deletes.extend(d for d in docs if d is not keep)
        if matching and article.article_id not in force_ids:
            plan.skipped.append(article)
        else:
            plan.updated.append(Update(article, keep))

    fetched_ids = {a.article_id for a in local}
    for article_id in sorted(set(force_ids) - fetched_ids):
        plan.warnings.append(f"FORCE_UPDATE_IDS: {article_id} not fetched")

    plan.deletion_skipped, plan.guard_error = _deletion_guard(
        fetched=len(local), store_ids=len(by_id),
        fetch_complete=fetch_complete, limited=limited,
    )
    if plan.deletion_skipped is None:
        plan.orphan_deletes = [d for article_id, docs in by_id.items()
                               if article_id not in fetched_ids for d in docs]
    return plan


def _deletion_guard(*, fetched: int, store_ids: int, fetch_complete: bool,
                    limited: bool) -> tuple[str | None, bool]:
    """(reason orphan deletion is skipped or None, whether that is an error)."""
    if limited:
        return "limited run", False
    if not fetch_complete:
        return "fetch incomplete", True
    if store_ids and fetched * 100 < MIN_FETCH_PERCENT * store_ids:
        return f"fetched {fetched} < {MIN_FETCH_PERCENT}% of {store_ids}", True
    return None, False


def _recency(doc: RemoteDoc) -> tuple[datetime, str]:
    """Sort key: latest `update_time` wins; a missing time counts as oldest."""
    return doc.update_time or _OLDEST, doc.name


def log_plan(plan: Plan, *, dry_run: bool) -> None:
    """Log the plan's warnings and deletion-guard result.

    A dry run also lists every planned action and the totals (last line).
    A tripped guard is logged as a WARNING; the caller turns `guard_error`
    into the exit code (a dry run still exits 0).
    """
    if dry_run:
        for article in plan.added:
            log.info("would add %s %s", article.article_id, article.display_name)
        for update in plan.updated:
            log.info("would update %s %s", update.article.article_id, update.article.display_name)
        for article in plan.skipped:
            log.info("would skip %s %s", article.article_id, article.display_name)
        for doc in plan.dedupe_deletes:
            log.info("would delete %s %s (duplicate)", doc.article_id, doc.display_name)
        for doc in plan.orphan_deletes:
            log.info("would delete %s %s", doc.article_id, doc.display_name)
    for warning in plan.warnings:
        log.warning("%s", warning)
    if plan.deletion_skipped:
        level = logging.WARNING if plan.guard_error else logging.INFO
        log.log(level, "deletion %s: %s",
                "would be skipped" if dry_run else "skipped", plan.deletion_skipped)
    if dry_run:
        log.info("plan: added=%d updated=%d skipped=%d dedup_removed=%d deleted=%d",
                 len(plan.added), len(plan.updated), len(plan.skipped),
                 len(plan.dedupe_deletes), len(plan.orphan_deletes))


class StoreWriter(Protocol):
    """The part of `kbsync.store.FileSearch` the executor uses."""

    def upload_many(self, store: str, articles: Sequence[LocalArticle],
                    labels: dict[str, str] | None = None) -> UploadReport: ...

    def delete_document(self, name: str) -> None: ...


@dataclass
class SyncResult:
    """Counts for the run's SUMMARY line."""

    added: int = 0
    updated: int = 0
    skipped: int = 0
    deleted: int = 0
    dedup_removed: int = 0
    failed: int = 0
    files_uploaded: int = 0
    chunks_estimated: int = 0


def execute_plan(plan: Plan, search: StoreWriter, store: str) -> SyncResult:
    """Apply `plan`: upload new versions, then delete what they replace, then
    duplicates, then orphans. An old document is deleted only after its
    article's new upload succeeded. Failures are counted, not raised.
    """
    result = SyncResult(skipped=len(plan.skipped))
    for article in plan.skipped:
        log.info("skipped %s %s", article.article_id, article.display_name)

    labels = {a.article_id: "added" for a in plan.added}
    labels.update({u.article.article_id: "updated" for u in plan.updated})
    to_upload = [*plan.added, *(u.article for u in plan.updated)]
    report = search.upload_many(store, to_upload, labels=labels) if to_upload else UploadReport()
    uploaded_ids = {article.article_id for article, _ in report.uploaded}
    result.added = sum(a.article_id in uploaded_ids for a in plan.added)
    result.updated = sum(u.article.article_id in uploaded_ids for u in plan.updated)
    result.files_uploaded = len(report.uploaded)
    result.chunks_estimated = report.chunks_estimated
    result.failed = len(report.failed)

    # An updated article whose upload failed keeps its old version.
    replaced = [u.old_doc for u in plan.updated if u.article.article_id in uploaded_ids]
    _, failed = _delete_all(search, replaced, "old version")
    result.failed += failed
    result.dedup_removed, failed = _delete_all(search, plan.dedupe_deletes, "duplicate")
    result.failed += failed
    result.deleted, failed = _delete_all(search, plan.orphan_deletes, None)
    result.failed += failed
    return result


def _delete_all(search: StoreWriter, docs: Sequence[RemoteDoc],
                reason: str | None) -> tuple[int, int]:
    """Delete `docs`, logging `deleted|failed <article_id> <display_name>`
    (with the reason appended, if any). Returns (deleted, failed) counts."""
    suffix = f" ({reason})" if reason else ""
    deleted = 0
    for doc in docs:
        try:
            search.delete_document(doc.name)
        except Exception as exc:  # noqa: BLE001 - reported per document
            log.error("failed %s %s%s: delete %s: %s",
                      doc.article_id, doc.display_name, suffix, doc.name, exc)
            continue
        deleted += 1
        log.info("deleted %s %s%s", doc.article_id, doc.display_name, suffix)
    return deleted, len(docs) - deleted
