"""Sync the Help Center into the Gemini File Search store, uploading only the delta.

Usage: python main.py [--dry-run]
Env: GEMINI_API_KEY (required), FILE_SEARCH_STORE_NAME, MAX_ARTICLES,
FORCE_UPDATE_IDS, RUN_SOURCE. A `.env` file in the working directory is read
first; variables already set win.

Exit codes: 0 ok (a dry run: whenever Zendesk and the store could be read),
1 an upload/delete failed, the fetch was incomplete, a deletion guard tripped
or the run crashed, 2 configuration error.
"""

import argparse
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Collection, Mapping, Protocol

from dotenv import find_dotenv, load_dotenv

from kbsync.delta import StoreWriter, execute_plan, log_plan, parse_force_ids, plan_delta
from kbsync.logs import setup_logging
from kbsync.markdown import LocalArticle, write_articles
from kbsync.store import FileSearch, RemoteDoc
from kbsync.zendesk import FetchResult, fetch_articles

ARTICLES_DIR = Path("articles")

log = logging.getLogger("main")


class Store(StoreWriter, Protocol):
    """The part of `kbsync.store.FileSearch` a sync run uses."""

    def find_or_create_store(self, create: bool = True) -> str | None: ...

    def list_documents(self, store: str) -> list[RemoteDoc]: ...


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    max_articles: int | None  # MAX_ARTICLES: a quick test run, orphans kept
    force_ids: Collection[str]  # FORCE_UPDATE_IDS: treated as changed
    run_source: str  # RUN_SOURCE: shown in the SUMMARY line


def load_config(env: Mapping[str, str]) -> Config:
    """Settings from the environment; ConfigError if they are unusable.

    GEMINI_API_KEY is only checked for presence here: FileSearch reads it.
    """
    if not env.get("GEMINI_API_KEY"):
        raise ConfigError("GEMINI_API_KEY is not set")
    max_articles = None
    if raw := env.get("MAX_ARTICLES", "").strip():
        error = ConfigError(f"MAX_ARTICLES must be a positive integer, got {raw!r}")
        try:
            max_articles = int(raw)
        except ValueError:
            raise error from None
        if max_articles < 1:
            raise error
    return Config(
        max_articles=max_articles,
        force_ids=parse_force_ids(env.get("FORCE_UPDATE_IDS")),
        run_source=env.get("RUN_SOURCE", "").strip() or "local",
    )


def run(config: Config, search: Store, fetch: Callable[..., FetchResult], *,
        out_dir: Path = ARTICLES_DIR, dry_run: bool = False,
        clock: Callable[[], float] = time.monotonic) -> int:
    """Fetch, convert, plan and apply one sync; return the exit code.

    A dry run reads Zendesk and the store, logs the plan and writes nothing
    to the store; it exits 1 only if the fetch was incomplete.
    """
    started = clock()
    fetched = fetch(max_articles=config.max_articles)
    local = [LocalArticle.from_file(p) for p in write_articles(fetched.articles, out_dir)]
    store = search.find_or_create_store(create=not dry_run)
    remote = search.list_documents(store) if store else []
    plan = plan_delta(local, remote, fetch_complete=fetched.fetch_complete,
                      limited=config.max_articles is not None, force_ids=config.force_ids)
    log_plan(plan, dry_run=dry_run)
    if dry_run:
        return 0 if fetched.fetch_complete else 1
    result = execute_plan(plan, search, store)
    log.info(
        "SUMMARY source=%s fetched=%d added=%d updated=%d skipped=%d deleted=%d "
        "dedup_removed=%d failed=%d files_uploaded=%d chunks_estimated=%d duration_s=%.1f",
        config.run_source, len(local), result.added, result.updated, result.skipped,
        result.deleted, result.dedup_removed, result.failed, result.files_uploaded,
        result.chunks_estimated, clock() - started,
    )
    # guard_error does not cover an incomplete fetch in a limited run.
    return 1 if result.failed or plan.guard_error or not fetched.fetch_complete else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="read Zendesk and the store, log the plan, change nothing")
    args = parser.parse_args(argv)
    load_dotenv(find_dotenv(usecwd=True))
    setup_logging()
    try:
        config = load_config(os.environ)
    except ConfigError as exc:
        log.error("config error: %s", exc)
        return 2
    try:
        return run(config, FileSearch.from_env(), fetch_articles, dry_run=args.dry_run)
    except Exception:
        log.exception("sync failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
