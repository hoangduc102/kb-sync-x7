"""Ask OptiBot a question, answered from the File Search store, with cited article URLs.

Usage: python ask.py ["question"]
Env: GEMINI_API_KEY (required), FILE_SEARCH_STORE_NAME, GEMINI_MODEL.
The answer goes to stdout; log lines (errors) go to stderr.
"""

import logging
import os
import sys
from dataclasses import dataclass

from dotenv import load_dotenv
from google import genai
from google.genai import types

from kbsync.logs import setup_logging
from kbsync.store import FileSearch

SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""

DEFAULT_QUESTION = "How do I add a YouTube video?"
# Seconds per attempt (the SDK retries 429/5xx itself). Without it a stalled
# request hangs the CLI, as the SDK sets no timeout.
REQUEST_TIMEOUT_S = 120
# Checked 2026-12-20: listed by models.list, named in the File Search supported
# models table, and answered a real file_search request with citations.
DEFAULT_MODEL = "gemini-3.6-flash"
# The SDK's default retry list without 429: once the free daily quota is used
# up, the API asks to retry in hours and the SDK would sleep that long.
RETRY_STATUS_CODES = [408, 500, 502, 503, 504, 529]

log = logging.getLogger("ask")


class AskError(Exception):
    """The model did not produce an answer."""


@dataclass(frozen=True)
class Reply:
    """The model's answer and the sources it cited (article URLs or file names)."""

    answer: str
    citations: tuple[str, ...]


def make_client(api_key: str) -> genai.Client:
    """A client that retries server errors but fails at once on 429."""
    retry = types.HttpRetryOptions(attempts=5, http_status_codes=RETRY_STATUS_CODES)
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(retry_options=retry))


def ask(client: genai.Client, store: str, question: str, model: str) -> Reply:
    """Answer `question` with the File Search tool over `store`.

    Raises AskError if the interaction did not complete.
    """
    interaction = client.interactions.create(
        model=model,
        input=question,
        system_instruction=SYSTEM_PROMPT,
        tools=[{"type": "file_search", "file_search_store_names": [store]}],
        timeout=REQUEST_TIMEOUT_S,
    )
    if interaction.status != "completed":
        raise AskError(f"interaction ended with status {interaction.status}")
    return extract_reply(interaction)


def extract_reply(interaction) -> Reply:
    """The model's text and the sources it cited, in order, without repeats.

    A `file_citation` is shown as the article URL from the document's custom
    metadata, or as its file name if the metadata is missing.
    """
    texts, citations = [], []
    for step in interaction.steps or []:
        if step.type != "model_output":
            continue
        for block in step.content or []:
            if block.type != "text":
                continue
            texts.append(block.text)
            for annotation in block.annotations or []:
                if annotation.type != "file_citation":
                    continue
                source = (annotation.custom_metadata or {}).get("article_url") or annotation.file_name
                if source and source not in citations:
                    citations.append(source)
    return Reply(answer="".join(texts), citations=tuple(citations))


def format_reply(question: str, reply: Reply) -> str:
    """The question, the answer, then one cited source per line."""
    lines = [f"Q: {question}", "", reply.answer.strip(), "", "Citations:"]
    lines += [f"- {source}" for source in reply.citations] or ["- (none)"]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    load_dotenv()
    setup_logging(stream=sys.stderr)
    question = " ".join(argv).strip() or DEFAULT_QUESTION
    model = os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL
    if not os.environ.get("GEMINI_API_KEY"):
        log.error("GEMINI_API_KEY is not set")
        return 2
    try:
        file_search = FileSearch(make_client(os.environ["GEMINI_API_KEY"]),
                                 store_name=os.environ.get("FILE_SEARCH_STORE_NAME") or None)
        store = file_search.find_or_create_store(create=False)
        if store is None:
            if file_search.store_name:
                log.error("store %s not found or not accessible (FILE_SEARCH_STORE_NAME)",
                          file_search.store_name)
            else:
                log.error("no File Search store found; run main.py first")
            return 2
        reply = ask(file_search.client, store, question, model)
    except Exception as exc:
        if getattr(exc, "status_code", None) == 429:
            log.error("rate limit or daily quota reached for %s; try another model "
                      "with GEMINI_MODEL: %s", model, exc)
        else:
            log.exception("ask failed (model=%s)", model)
        return 1
    print(format_reply(question, reply))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
