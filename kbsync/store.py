"""Gemini File Search store: find or create it, list, upload and delete documents.

Sync state lives on the store itself: every document carries the article's
`article_id`, `content_hash` and `article_url` as custom metadata.
"""

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable, Mapping, TypeVar

import httpx2  # google-genai's HTTP transport
from google import genai
from google.genai import errors, types

from kbsync.chunking import CHUNK_MAX_TOKENS, CHUNK_OVERLAP_TOKENS, estimate_chunks
from kbsync.markdown import LocalArticle

STORE_DISPLAY_NAME = "optibot-kb"
# Checked with models.list (2026-12-19); the File Search guide creates stores with it.
EMBEDDING_MODEL = "models/gemini-embedding-2"
MIME_TYPE = "text/markdown"

RETRIES = 3  # extra attempts after the first one
BACKOFF_S = 5.0  # doubled after every failed attempt; free-tier RPM is low
POLL_S = 2.0
OPERATION_TIMEOUT_S = 300.0
UPLOAD_WORKERS = 2
LIST_PAGE_SIZE = 20  # API maximum

# google.rpc codes worth another try when an upload operation ends in error:
# DEADLINE_EXCEEDED, RESOURCE_EXHAUSTED, INTERNAL, UNAVAILABLE.
TRANSIENT_RPC_CODES = {4, 8, 13, 14}

log = logging.getLogger(__name__)

T = TypeVar("T")


class OperationError(Exception):
    """An upload operation finished with an error."""

    def __init__(self, error: dict):
        self.code = error.get("code")
        super().__init__(f"operation failed: code={self.code} {error.get('message', '')}".strip())


class OperationTimeout(Exception):
    pass


@dataclass(frozen=True)
class RemoteDoc:
    """A document in the store, with the metadata the sync relies on."""

    name: str
    display_name: str | None
    article_id: str | None
    content_hash: str | None
    article_url: str | None
    update_time: datetime | None


@dataclass
class UploadReport:
    uploaded: list[tuple[LocalArticle, str]] = field(default_factory=list)  # (article, doc name)
    failed: list[tuple[LocalArticle, Exception]] = field(default_factory=list)
    chunks_estimated: int = 0


class FileSearch:
    def __init__(
        self,
        client: genai.Client,
        *,
        store_name: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.client = client
        self.store_name = store_name  # full resource name, overrides the display-name lookup
        self._sleep = sleep

    @classmethod
    def from_env(cls) -> "FileSearch":
        """Client from GEMINI_API_KEY (KeyError if unset); store from FILE_SEARCH_STORE_NAME."""
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        return cls(client, store_name=os.environ.get("FILE_SEARCH_STORE_NAME") or None)

    def find_or_create_store(self, create: bool = True) -> str | None:
        """Return the store's resource name.

        Uses `store_name` if given, else the store named `optibot-kb`, else
        creates one. With `create=False` (dry run) a missing store gives None;
        a missing named store is an error otherwise, as it cannot be created
        under that name.
        """
        if self.store_name:
            try:
                return self.client.file_search_stores.get(name=self.store_name).name
            except errors.ClientError as exc:
                if exc.code in (403, 404) and not create:  # 403: "or it may not exist"
                    return None
                raise
        matches = [s for s in self.client.file_search_stores.list()
                   if s.display_name == STORE_DISPLAY_NAME]
        if matches:
            latest = datetime.max.replace(tzinfo=timezone.utc)
            matches.sort(key=lambda s: s.create_time or latest)
            if len(matches) > 1:
                log.warning("%d stores named %s, using the oldest: %s",
                            len(matches), STORE_DISPLAY_NAME, matches[0].name)
            return matches[0].name
        if not create:
            return None
        store = self.client.file_search_stores.create(
            config=types.CreateFileSearchStoreConfig(
                display_name=STORE_DISPLAY_NAME, embedding_model=EMBEDDING_MODEL
            )
        )
        log.info("created store %s (%s, %s)", store.name, STORE_DISPLAY_NAME, EMBEDDING_MODEL)
        return store.name

    def list_documents(self, store: str) -> list[RemoteDoc]:
        """All documents in the store (the SDK pager follows page tokens)."""
        docs = self.client.file_search_stores.documents.list(
            parent=store, config=types.ListDocumentsConfig(page_size=LIST_PAGE_SIZE)
        )
        return [_remote_doc(doc) for doc in docs]

    def upload(self, store: str, article: LocalArticle) -> str:
        """Upload one Markdown file and wait until it is indexed.

        Returns the new document's resource name.
        """
        return self._with_retries(lambda: self._upload_once(store, article),
                                  f"upload {article.display_name}")

    def upload_many(
        self,
        store: str,
        articles: Iterable[LocalArticle],
        labels: Mapping[str, str] | None = None,
        workers: int = UPLOAD_WORKERS,
    ) -> UploadReport:
        """Upload files on a small thread pool. Failures are collected, not raised.

        Logs `<action> <article_id> <display_name>` per file, the action taken
        from `labels` by article id (`added`/`updated`, default `uploaded`),
        or `failed ...` on error, then the totals.
        """
        report = UploadReport()
        labels = labels or {}

        def upload_one(article: LocalArticle) -> tuple[LocalArticle, str | Exception]:
            try:
                return article, self.upload(store, article)
            except Exception as exc:  # noqa: BLE001 - reported per file
                return article, exc

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for article, result in pool.map(upload_one, articles):
                if isinstance(result, Exception):
                    report.failed.append((article, result))
                    log.error("failed %s %s: %s",
                              article.article_id, article.display_name, result)
                    continue
                chunks = estimate_chunks(article.path.read_text(encoding="utf-8"))
                report.uploaded.append((article, result))
                report.chunks_estimated += chunks
                log.info("%s %s %s chunks_estimated=%d",
                         labels.get(article.article_id, "uploaded"),
                         article.article_id, article.display_name, chunks)
        log.info("upload totals: files_uploaded=%d chunks_estimated=%d failed=%d",
                 len(report.uploaded), report.chunks_estimated, len(report.failed))
        return report

    def delete_document(self, name: str) -> None:
        """Delete a document and its chunks (`force=True`).

        A 404 on a retry means an earlier attempt deleted it after all.
        """
        attempts = 0

        def delete() -> None:
            nonlocal attempts
            attempts += 1
            try:
                self.client.file_search_stores.documents.delete(
                    name=name, config=types.DeleteDocumentConfig(force=True)
                )
            except errors.ClientError as exc:
                if exc.code != 404 or attempts == 1:
                    raise
                log.info("%s already deleted", name)

        self._with_retries(delete, f"delete {name}")

    def _upload_once(self, store: str, article: LocalArticle) -> str:
        operation = self.client.file_search_stores.upload_to_file_search_store(
            file_search_store_name=store,
            file=str(article.path),
            config=types.UploadToFileSearchStoreConfig(
                display_name=article.display_name,
                mime_type=MIME_TYPE,
                custom_metadata=[
                    types.CustomMetadata(key="article_id", string_value=article.article_id),
                    types.CustomMetadata(key="content_hash", string_value=article.content_hash),
                    types.CustomMetadata(key="article_url", string_value=article.url),
                ],
                chunking_config=types.ChunkingConfig(
                    white_space_config=types.WhiteSpaceConfig(
                        max_tokens_per_chunk=CHUNK_MAX_TOKENS,
                        max_overlap_tokens=CHUNK_OVERLAP_TOKENS,
                    )
                ),
            ),
        )
        operation = self._wait(operation)
        if operation.error:
            raise OperationError(operation.error)
        if not (operation.response and operation.response.document_name):
            raise OperationError({"message": "operation done without a document name"})
        return operation.response.document_name

    def _wait(self, operation: T) -> T:
        """Poll until done. A failed status read is retried here, not by
        re-uploading, so it cannot leave a duplicate document behind."""
        deadline = time.monotonic() + OPERATION_TIMEOUT_S
        while not operation.done:
            if time.monotonic() > deadline:
                raise OperationTimeout(f"{operation.name} not done after {OPERATION_TIMEOUT_S:.0f}s")
            self._sleep(POLL_S)
            try:
                operation = self.client.operations.get(operation)
            except Exception as exc:
                if not _is_transient(exc):
                    raise
                log.warning("polling %s failed, will poll again: %s", operation.name, exc)
        return operation

    def _with_retries(self, call: Callable[[], T], what: str) -> T:
        for attempt in range(RETRIES + 1):
            if attempt:
                self._sleep(BACKOFF_S * 2 ** (attempt - 1))
            try:
                return call()
            except Exception as exc:
                if attempt == RETRIES or not _is_transient(exc):
                    raise
                log.warning("%s failed (attempt %d/%d), retrying: %s",
                            what, attempt + 1, RETRIES + 1, exc)
        raise AssertionError("unreachable")


def _is_transient(exc: Exception) -> bool:
    """429, 5xx, network errors and transient operation errors.

    A poll timeout is not retried: the upload may still finish, and a second
    upload would leave a duplicate document.
    """
    if isinstance(exc, errors.APIError):
        return exc.code == 429 or (exc.code or 0) >= 500
    if isinstance(exc, OperationError):
        return exc.code in TRANSIENT_RPC_CODES
    return isinstance(exc, httpx2.TransportError)


def _remote_doc(doc: types.Document) -> RemoteDoc:
    meta = {m.key: m.string_value for m in doc.custom_metadata or []}
    return RemoteDoc(
        name=doc.name,
        display_name=doc.display_name,
        article_id=meta.get("article_id"),
        content_hash=meta.get("content_hash"),
        article_url=meta.get("article_url"),
        update_time=doc.update_time,
    )
