import io
import logging

import pytest

from kbsync.logs import setup_logging

KEY = "AIzaSyTEST-secret-key-123"


@pytest.fixture
def log_output(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    stream = io.StringIO()
    setup_logging(stream=stream)
    yield stream
    root.handlers[:], root.level = saved


def test_key_is_hidden_in_a_logged_exception(log_output):
    try:
        raise RuntimeError(f"403 for https://api.example/upload?key={KEY}")
    except RuntimeError:
        logging.getLogger("kbsync.store").exception("upload failed")

    out = log_output.getvalue()
    assert "upload failed" in out
    assert "RuntimeError" in out
    assert KEY not in out
    assert "[REDACTED]" in out


def test_key_is_hidden_when_passed_as_an_argument(log_output):
    logging.getLogger("kbsync").warning("client built with key=%s, retry %d", KEY, 2)

    out = log_output.getvalue()
    assert KEY not in out
    assert "key=[REDACTED], retry 2" in out


def test_nothing_is_redacted_without_a_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    stream = io.StringIO()
    try:
        setup_logging(stream=stream)
        logging.getLogger("kbsync").info("plain %s", "message")
    finally:
        root.handlers[:], root.level = saved
    assert "INFO plain message" in stream.getvalue()


def test_key_set_after_setup_is_still_hidden(monkeypatch):
    # main.py may load .env after logging is configured.
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    stream = io.StringIO()
    try:
        setup_logging(stream=stream)
        monkeypatch.setenv("GEMINI_API_KEY", KEY)
        logging.getLogger("kbsync").error("bad key %s", KEY)
    finally:
        root.handlers[:], root.level = saved
    assert KEY not in stream.getvalue()
