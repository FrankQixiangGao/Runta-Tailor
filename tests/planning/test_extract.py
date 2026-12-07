"""The Claude call, with a fake client: what we send and how we handle the answer.

No network. The real call has never been made in development.
"""

from types import SimpleNamespace

import pytest

from backend.planning.extract import ClaudeExtractor, ExtractionError, NoTaskError, fields_from_model_json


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


def test_sends_the_description_as_user_data_and_returns_checked_fields():
    fake = FakeClaude("end_turn", '{"task_size":"S","usage":"always_on","budget_usd":20,"runs_per_day":null}')

    fields = ClaudeExtractor(fake)("Summarize my inbox daily.", {"budget_usd": "20 bucks"})

    assert (fields.task_size, fields.usage, fields.budget_usd) == ("S", "always_on", 20)
    assert (fields.runs_per_day, fields.runs_per_day_is_default) == (1, True)
    assert fake.request["model"] == "claude-haiku-5-5"
    # The user's text goes only in the user message, never into the system prompt.
    sent = fake.request["messages"]
    assert len(sent) == 1 and sent[0]["role"] == "user"
    assert "Task description: Summarize my inbox daily." in sent[0]["content"]
    assert "20 bucks" in sent[0]["content"]  # the follow-up answer travels with it
    assert "Summarize my inbox" not in fake.request["system"]
    assert fake.request["output_config"]["format"]["type"] == "json_schema"


def test_a_refusal_or_cut_off_answer_is_an_extraction_error():
    with pytest.raises(ExtractionError):
        ClaudeExtractor(FakeClaude("refusal", None))("anything", {})
    with pytest.raises(ExtractionError):
        ClaudeExtractor(FakeClaude("max_tokens", '{"task_size":"S"'))("anything", {})


@pytest.mark.parametrize("bad", ["not json", "null", "[]", '{"task_size":"huge","usage":"test"}', '{"task_size":"S","usage":"test","budget_usd":-1,"runs_per_day":1}'])
def test_bad_model_output_is_an_extraction_error(bad):
    with pytest.raises(ExtractionError):
        fields_from_model_json(bad)


def test_a_message_with_no_task_is_reported_as_no_task():
    with pytest.raises(NoTaskError):
        fields_from_model_json('{"task_size":"S","usage":"test","budget_usd":null,"runs_per_day":null,"has_task":false}')
    # has_task true is simply dropped: the four fields are checked as before.
    fields = fields_from_model_json('{"task_size":"S","usage":"test","budget_usd":20,"runs_per_day":2,"has_task":true}')
    assert (fields.budget_usd, fields.runs_per_day) == (20, 2)


def test_out_of_range_numbers_from_the_model_get_their_own_message():
    with pytest.raises(ExtractionError, match="out of range"):
        fields_from_model_json('{"task_size":"S","usage":"test","budget_usd":20,"runs_per_day":5000}')
