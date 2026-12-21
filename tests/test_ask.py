from types import SimpleNamespace

import pytest
from google.genai.interactions import Interaction

import ask

YOUTUBE_URL = "https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns"
WALL_URL = "https://support.optisigns.com/hc/en-us/articles/33382537925267-Making-a-Video-Wall"


def citation(url=None, file_name=None):
    cite = {"type": "file_citation"}
    if url:
        cite["custom_metadata"] = {"article_id": "1", "article_url": url}
    if file_name:
        cite["file_name"] = file_name
    return cite


def interaction(*texts, status="completed"):
    """An interaction whose model output holds `texts`, each (text, [annotations])."""
    return Interaction.model_validate({
        "status": status,
        "steps": [
            {"type": "user_input", "content": [{"type": "text", "text": "q"}]},
            {"type": "model_output", "content": [
                {"type": "text", "text": text, "annotations": annotations}
                for text, annotations in texts
            ]},
        ],
    })


def test_citation_maps_to_article_url():
    reply = ask.extract_reply(interaction(("Use the YouTube app.", [citation(YOUTUBE_URL)])))

    assert reply.answer == "Use the YouTube app."
    assert reply.citations == (YOUTUBE_URL,)


def test_citations_are_deduplicated_in_order_with_file_name_fallback():
    reply = ask.extract_reply(interaction(
        ("Open the app. ", [citation(YOUTUBE_URL), citation(file_name="99-no-meta.md")]),
        ("Add a video wall.", [citation(WALL_URL), citation(YOUTUBE_URL),
                               {"type": "url_citation", "url": "https://elsewhere.example"}]),
    ))

    assert reply.answer == "Open the app. Add a video wall."
    assert reply.citations == (YOUTUBE_URL, "99-no-meta.md", WALL_URL)


class FakeInteractions:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def test_ask_grounds_the_question_on_the_store():
    interactions = FakeInteractions(interaction(("Answer.", [citation(YOUTUBE_URL)])))
    client = SimpleNamespace(interactions=interactions)

    reply = ask.ask(client, "fileSearchStores/kb", "How do I add a YouTube video?", model="m-1")

    assert reply == ask.Reply("Answer.", (YOUTUBE_URL,))
    call = interactions.calls[0]
    assert call["model"] == "m-1"
    assert call["input"] == "How do I add a YouTube video?"
    assert call["system_instruction"].startswith("You are OptiBot, the customer-support bot")
    assert call["tools"] == [{"type": "file_search", "file_search_store_names": ["fileSearchStores/kb"]}]
    assert call["timeout"] > 0  # the SDK sets none, and a stalled request would hang the CLI


def test_ask_rejects_an_interaction_that_did_not_complete():
    client = SimpleNamespace(interactions=FakeInteractions(interaction(status="failed")))

    with pytest.raises(ask.AskError, match="failed"):
        ask.ask(client, "fileSearchStores/kb", "q", model="m-1")


def test_client_does_not_retry_rate_limits():
    # On a used-up daily quota the API asks to retry in hours; retrying 429
    # made ask.py sleep that long instead of failing.
    retry = ask.make_client("test-key")._api_client._http_options.retry_options

    assert 429 not in retry.http_status_codes
    assert 503 in retry.http_status_codes
