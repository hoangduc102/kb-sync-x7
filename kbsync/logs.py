"""Logging setup: plain text to stdout, with the API key redacted."""

import logging
import os
import sys
from typing import TextIO

REDACTED = "[REDACTED]"
FORMAT = "%(asctime)s %(levelname)s %(message)s"


class RedactFilter(logging.Filter):
    """Replace GEMINI_API_KEY in the message, its arguments and any exception text.

    The key is read from the environment per record, so it is hidden even if
    it is set (e.g. from `.env`) after logging was configured.

    Attach it to a handler (not a logger) so it sees records from every logger.
    The exception is rendered here, redacted, and stored in `exc_text`, which
    the formatter then uses as is.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        secret = os.environ.get("GEMINI_API_KEY")
        if not secret:
            return True
        record.msg = record.getMessage().replace(secret, REDACTED)
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = record.exc_text.replace(secret, REDACTED)
        if record.stack_info:
            record.stack_info = record.stack_info.replace(secret, REDACTED)
        return True


def setup_logging(stream: TextIO | None = None, level: int = logging.INFO) -> None:
    """Send log records to `stream` (stdout by default), hiding GEMINI_API_KEY.

    Replaces the root logger's handlers. HTTP client loggers are kept at
    WARNING: one INFO line per request would bury the per-article lines.
    """
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(logging.Formatter(FORMAT))
    handler.addFilter(RedactFilter())
    root = logging.getLogger()
    for old in root.handlers[:]:
        root.removeHandler(old)
    root.addHandler(handler)
    root.setLevel(level)
    for name in ("httpx", "httpx2", "httpcore", "google_genai"):
        logging.getLogger(name).setLevel(logging.WARNING)
