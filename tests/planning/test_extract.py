"""The Claude call, with a fake client: what we send and how we handle the answer.

No network. The real call has never been made in development.
"""

import json
from types import SimpleNamespace

import pytest

from backend.planning.extract import ClaudeExtractor, ExtractionError, fields_from_model_json


class FakeClaude:
    """Looks enough like anthropic.Anthropic for the one call we make."""

    def __init__(self, stop_reason: str, text: str | None):
        content = [] if text is None else [SimpleNamespace(type="text", text=text)]
        self._response = SimpleNamespace(stop_reason=stop_reason, content=content)
        self.request = None
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **request):
        self.request = request
        return self._response


def answer(**changes) -> str:
    """A model answer in the shape OUTPUT_SCHEMA asks for."""
    fields = {
        "has_task": True,
        "task_size": "S",
        "usage": "always_on",
        "task_kind": "reading",
        "runs_per_day": None,
        "budget_usd": None,
        "no_budget": False,
        "needs_credentials": None,
        "target_domains": [],
    }
    return json.dumps({**fields, **changes})


def test_sends_the_message_as_user_data_and_returns_checked_fields():
    fake = FakeClaude("end_turn", answer(budget_usd=20))

    found = ClaudeExtractor(fake)("Summarize my inbox daily, about 20", "budget_usd")

    assert (found.task.task_size, found.task.usage, found.task.task_kind) == ("S", "always_on", "reading")
    assert (found.budget_usd, found.runs_per_day) == (20, None)
    assert fake.request["model"] == "claude-haiku-5-5"
    # The user's text goes only in the user message, never into the system prompt.
    sent = fake.request["messages"]
    assert len(sent) == 1 and sent[0]["role"] == "user"
    assert "User's message: Summarize my inbox daily, about 20" in sent[0]["content"]
    # The question just asked travels with it, so a short answer can be read.
    assert "The assistant's last question: What is your monthly budget" in sent[0]["content"]
    assert "Summarize my inbox" not in fake.request["system"]
    assert fake.request["output_config"]["format"]["type"] == "json_schema"


def test_a_refusal_or_cut_off_answer_is_an_extraction_error():
    with pytest.raises(ExtractionError):
        ClaudeExtractor(FakeClaude("refusal", None))("anything", None)
    with pytest.raises(ExtractionError):
        ClaudeExtractor(FakeClaude("max_tokens", '{"task_size":"S"'))("anything", None)


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        "null",
        "[]",
        '{"task_size":"S","usage":"test"}',  # no has_task
        answer(task_size="huge"),
        answer(task_kind="hacking"),
        answer(budget_usd=-1),
    ],
)
def test_bad_model_output_is_an_extraction_error(bad):
    with pytest.raises(ExtractionError):
        fields_from_model_json(bad)


def test_a_message_with_no_task_keeps_its_other_values():
    found = fields_from_model_json(answer(has_task=False, task_size="huge", runs_per_day=3))
    assert found.task is None  # the task fields are ignored, even if odd
    assert found.runs_per_day == 3


def test_out_of_range_numbers_from_the_model_get_their_own_message():
    with pytest.raises(ExtractionError, match="out of range"):
        fields_from_model_json(answer(runs_per_day=5000))


def test_odd_domains_are_dropped_not_fatal():
    found = fields_from_model_json(
        answer(target_domains=["Shop.Example.com", "https://evil.example/x", "my site", 42, "news.example.org"])
    )
    assert found.target_domains == ["shop.example.com", "news.example.org"]


def test_credentials_pass_through_and_may_be_unknown():
    found = fields_from_model_json(answer(needs_credentials=None))
    assert found.needs_credentials is None


def test_an_overlong_domain_is_dropped_not_fatal():
    found = fields_from_model_json(answer(target_domains=["a" * 120 + ".com", "ok.example.com"]))
    assert found.target_domains == ["ok.example.com"]


def test_the_model_can_be_changed_but_defaults_to_haiku():
    fake = FakeClaude("end_turn", answer())
    ClaudeExtractor(fake)("Summarize my inbox", None)
    assert fake.request["model"] == "claude-haiku-5-5"

    ClaudeExtractor(fake, "claude-sonnet-5-5")("Summarize my inbox", None)
    assert fake.request["model"] == "claude-sonnet-5-5"



def test_the_models_sense_of_how_often_the_data_changes_is_kept_with_its_reason():
    found = fields_from_model_json(
        answer(data_changes="hourly", data_changes_reason="Weather models publish new forecasts about every hour.", time_of_day="morning")
    )
    assert found.task.data_changes == "hourly"
    assert found.task.data_changes_reason == "Weather models publish new forecasts about every hour."
    assert found.time_of_day == "morning"


@pytest.mark.parametrize(
    "reason, kept",
    [
        ('Weather "updates"\n hourly', "Weather 'updates' hourly"),  # one line, no double quotes
        ("See https://example.com for details", ""),  # no links on the page
        ("x" * 300, None),  # cut short
    ],
)
def test_the_reason_is_made_safe_to_quote(reason, kept):
    found = fields_from_model_json(answer(data_changes="hourly", data_changes_reason=reason))
    if kept is None:
        assert len(found.task.data_changes_reason) <= 120
    else:
        assert found.task.data_changes_reason == kept


def test_older_answers_without_the_new_fields_still_work():
    found = fields_from_model_json(answer())
    assert found.task.data_changes == "unknown" and found.time_of_day is None
