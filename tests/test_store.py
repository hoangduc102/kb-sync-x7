from types import SimpleNamespace

import pytest
from google.genai import errors, types

from kbsync.markdown import LocalArticle
from kbsync.store import FileSearch

STORE = "fileSearchStores/test-store"
DOC = f"{STORE}/documents/doc-1"


def api_error(code: int) -> errors.APIError:
    cls = errors.ClientError if code < 500 else errors.ServerError
    return cls(code, {"error": {"code": code, "message": "boom", "status": "X"}})


def done_operation() -> types.UploadToFileSearchStoreOperation:
    return types.UploadToFileSearchStoreOperation(
        name=f"{STORE}/upload/operations/op-1",
        done=True,
        response=types.UploadToFileSearchStoreResponse(document_name=DOC),
    )


class FakeStores:
    """Answers upload calls from a script: an exception is raised, anything else returned."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def upload_to_file_search_store(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.script.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
def article(tmp_path):
    path = tmp_path / "123-x.md"
    path.write_text("Article URL: https://example.com/123-x\n\n# T\n\nbody\n", encoding="utf-8")
    return LocalArticle.from_file(path)


def make_search(script):
    stores = FakeStores(script)
    client = SimpleNamespace(file_search_stores=stores)
    return FileSearch(client, sleep=lambda s: None), stores


def test_upload_sends_metadata_and_chunking_config(article):
    search, stores = make_search([done_operation()])

    assert search.upload(STORE, article) == DOC

    config = stores.calls[0]["config"]
    assert config.display_name == "123-x.md"
    assert {m.key: m.string_value for m in config.custom_metadata} == {
        "article_id": "123",
        "content_hash": article.content_hash,
        "article_url": "https://example.com/123-x",
    }
    ws = config.chunking_config.white_space_config
    assert (ws.max_tokens_per_chunk, ws.max_overlap_tokens) == (400, 40)


def test_upload_retries_rate_limits_and_server_errors(article):
    search, stores = make_search([api_error(429), api_error(503), done_operation()])

    assert search.upload(STORE, article) == DOC
    assert len(stores.calls) == 3


def test_upload_gives_up_after_three_retries(article):
    search, stores = make_search([api_error(429)] * 4)

    with pytest.raises(errors.ClientError):
        search.upload(STORE, article)
    assert len(stores.calls) == 4


def test_upload_does_not_retry_other_client_errors(article):
    search, stores = make_search([api_error(400), done_operation()])

    with pytest.raises(errors.ClientError):
        search.upload(STORE, article)
    assert len(stores.calls) == 1


def test_upload_many_logs_one_action_line_per_file(article, caplog):
    search, _ = make_search([done_operation()])

    with caplog.at_level("INFO", logger="kbsync.store"):
        report = search.upload_many(STORE, [article], labels={"123": "updated"})

    assert report.uploaded == [(article, DOC)]
    assert "updated 123 123-x.md chunks_estimated=1" in caplog.messages
    assert "files_uploaded=1 chunks_estimated=1 failed=0" in caplog.messages[-1]


def test_upload_many_logs_failures_in_the_action_format(article, caplog):
    search, _ = make_search([api_error(400)])

    with caplog.at_level("INFO", logger="kbsync.store"):
        report = search.upload_many(STORE, [article])

    assert [a for a, _ in report.failed] == [article]
    assert any(m.startswith("failed 123 123-x.md: ") for m in caplog.messages)


class FakeDocuments:
    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def delete(self, **kwargs):
        self.calls += 1
        assert kwargs["config"].force is True
        if outcome := self.script.pop(0):
            raise outcome


def test_delete_that_hits_404_on_retry_counts_as_done():
    # The first attempt deleted the doc server-side but returned 503.
    documents = FakeDocuments([api_error(503), api_error(404)])
    client = SimpleNamespace(file_search_stores=SimpleNamespace(documents=documents))

    FileSearch(client, sleep=lambda s: None).delete_document(DOC)

    assert documents.calls == 2


def test_dry_run_treats_a_missing_named_store_as_absent():
    # The API answers 403 PERMISSION_DENIED ("... or it may not exist").
    def get(name):
        raise api_error(403)

    client = SimpleNamespace(file_search_stores=SimpleNamespace(get=get))
    search = FileSearch(client, store_name="fileSearchStores/gone")

    assert search.find_or_create_store(create=False) is None
    with pytest.raises(errors.ClientError):
        search.find_or_create_store(create=True)
