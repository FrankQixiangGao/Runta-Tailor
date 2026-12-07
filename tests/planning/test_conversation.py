"""Slot filling, turn by turn. Messages are read by the mock extractor, so these
tests also show what a real conversation looks like. No network."""

import pytest

from backend.mock import mock_extract
from backend.planning.conversation import ChatState, Question, Ready, next_turn


def chat(*messages: str) -> tuple[ChatState, Question | Ready]:
    """Plays the messages in order, the way the page does: each turn gets the last state."""
    state = ChatState()
    turn = None
    for message in messages:
        state, turn = next_turn(state, mock_extract(message, state.pending))
    return state, turn


# --- Frank's three key tests ------------------------------------------------


def test_frequency_first_then_task_does_not_ask_for_the_frequency_again():
    state, turn = chat("3 time a day")
    # Says back what it understood instead of repeating a stock sentence.
    assert turn.slot == "task"
    assert turn.text.startswith("Got it: 3 times a day.")

    state, turn = chat("3 time a day", "Summarize my inbox")
    assert turn.slot == "budget_usd"  # the frequency is remembered: next missing slot is the budget
    assert state.runs_per_day == 3
    assert turn.text.startswith("Got it: a light task.")


def test_everything_in_one_message_goes_straight_to_the_plan():
    _, turn = chat("Run a small scraping script 3 times a day, budget $40")
    assert isinstance(turn, Ready)
    assert (turn.fields.runs_per_day, turn.fields.budget_usd, turn.fields.task_size) == (3, 40, "M")


def test_unsure_answers_get_one_more_try_then_the_default_and_a_note():
    _, turn = chat("Summarize my inbox", "I'm not sure")
    assert turn.slot == "runs_per_day"  # asked a second time, in other words
    assert "I will assume once a day" in turn.text

    _, turn = chat("Summarize my inbox", "I'm not sure", "I'm not sure")
    assert turn.slot == "budget_usd"  # no third frequency question: it moved on
    assert turn.text.startswith("I will assume it runs once a day")

    _, turn = chat("Summarize my inbox", "I'm not sure", "I'm not sure", "no idea", "no idea")
    assert isinstance(turn, Ready)  # never stuck in a loop
    assert turn.fields.runs_per_day == 1 and turn.fields.runs_per_day_is_default is True
    assert turn.fields.budget_usd is None
    assert "I will assume there is no budget" in turn.text


# --- More -------------------------------------------------------------------


def test_a_later_value_replaces_an_earlier_one_but_nothing_is_erased():
    state, _ = chat("Summarize my inbox 3 times a day", "Actually twice a day")
    assert state.runs_per_day == 2
    assert state.task is not None  # "Actually twice a day" names no task, so the task stays


def test_a_bare_number_answers_the_question_just_asked():
    _, turn = chat("Summarize my inbox", "2", "about 30")
    assert isinstance(turn, Ready)
    assert (turn.fields.runs_per_day, turn.fields.budget_usd) == (2, 30)


def test_no_budget_is_an_answer_not_a_reason_to_ask_again():
    _, turn = chat("Summarize my inbox every morning", "no budget")
    assert isinstance(turn, Ready)
    assert turn.fields.budget_usd is None
    assert turn.text.startswith("Got it: no budget.")


def test_the_same_question_never_comes_back_word_for_word():
    _, first = chat("Hi")
    _, second = chat("Hi", "hello")
    assert first.slot == second.slot == "task"
    assert first.text != second.text


def test_the_page_cannot_send_an_invalid_state():
    with pytest.raises(ValueError):
        ChatState.model_validate({"runs_per_day": 0})
    with pytest.raises(ValueError):
        ChatState.model_validate({"asked": {"password": 1}})
    with pytest.raises(ValueError):
        ChatState.model_validate({"task": {"task_size": "XL", "usage": "test"}})


# --- Task: no default, asked in new words ---------------------------------


def test_the_task_is_never_defaulted_and_never_asked_the_same_way_twice_in_a_row():
    texts = [chat(*["hmm"] * n)[1].text for n in range(1, 6)]
    assert all(text for text in texts)
    assert all(earlier != later for earlier, later in zip(texts, texts[1:]))
    _, turn = chat(*["hmm"] * 5)
    assert turn.slot == "task"  # still asking: there is no default task


# --- The one key question: anything to remember between runs? -------------


def test_key_question_is_asked_only_when_unknown_and_only_after_the_three_slots():
    # "Monitor my website" does not say whether it keeps state.
    _, turn = chat("Monitor my website uptime", "3 times a day")
    assert turn.slot == "budget_usd"  # the three slots come first
    _, turn = chat("Monitor my website uptime", "3 times a day", "$20")
    assert turn.slot == "needs_state"
    assert turn.text.endswith("Does your agent need to remember anything between runs (files, a login session, a cache)?")


def test_key_question_yes_keeps_the_usual_suspend_no_suspends_sooner():
    _, yes = chat("Monitor my website uptime", "once a day", "$20", "yes")
    assert yes.fields.needs_state is True and yes.fields.usage == "always_on"
    assert yes.text.startswith("Got it: it keeps state between runs.")

    _, no = chat("Monitor my website uptime", "once a day", "$20", "no")
    assert no.fields.needs_state is False
    assert (no.fields.usage, no.fields.quick_suspend) == ("always_on", True)
    assert (yes.fields.usage, yes.fields.quick_suspend) == ("always_on", False)


def test_key_question_unclear_answer_assumes_no_and_says_so():
    _, turn = chat("Monitor my website uptime", "once a day", "$20", "hmm")
    assert isinstance(turn, Ready)
    assert turn.fields.needs_state is False and turn.fields.needs_state_is_assumed is True
    assert "I will assume it needs nothing kept between runs" in turn.text


def test_a_first_message_with_everything_skips_the_key_question_too():
    _, turn = chat("Monitor my website uptime once a day, budget $20")
    assert isinstance(turn, Ready)
    assert turn.fields.needs_state_is_assumed is True


# --- Defaults for the plan --------------------------------------------------


def test_defaults_never_shut_down_few_runs_suspend_sooner():
    _, few = chat("Scrape prices from shop.example.com twice a day, budget $40")
    assert (few.fields.usage, few.fields.quick_suspend) == ("always_on", True)
    assert few.fields.target_domains == ["shop.example.com"]

    _, many = chat("Run a small scraping script 3 times a day, budget $40")
    assert (many.fields.usage, many.fields.quick_suspend) == ("always_on", False)  # rule 1 then suggests 4 min

    _, trial = chat("Try a small scraping script 3 times a day, budget $40")
    assert trial.fields.usage == "test"


def test_a_task_that_needs_a_login_is_marked_for_the_secrets_advice():
    _, turn = chat("Summarize my inbox every morning, no budget")
    assert turn.fields.needs_credentials is True


# --- Found in review --------------------------------------------------------


def test_an_answer_that_sounds_like_a_task_does_not_replace_the_task():
    state, _ = chat("Run our repo's tests every night", "about 30 dollars for this little project")
    assert state.task.task_size == "L"  # still the heavy task
    assert state.budget_usd == 30


def test_a_budget_given_instead_of_the_frequency_is_not_an_unclear_answer():
    state, turn = chat("Monitor my website uptime", "$20")
    assert state.budget_usd == 20 and state.runs_per_day is None  # "$20" is not also 20 runs
    assert turn.slot == "runs_per_day"
    assert state.asked["runs_per_day"] == 1  # the user answered something else: not counted
    _, turn = chat("Monitor my website uptime", "$20", "not sure")
    assert turn.slot == "runs_per_day"  # one unclear answer: asked once more, no default yet


def test_big_budgets_are_written_out():
    _, turn = chat("Monitor my website uptime", "$1000000")
    assert turn.text.startswith("Got it: a $1,000,000 monthly budget.")


def test_messages_stay_at_three_sentences_or_fewer():
    for messages in [("hmm", "hmm"), ("Summarize my inbox", "not sure", "not sure", "no idea", "no idea")]:
        _, turn = chat(*messages)
        assert turn.text.count(". ") + turn.text.count("? ") + 1 <= 3, turn.text


def test_ask_counts_from_the_page_must_be_sane():
    with pytest.raises(ValueError):
        ChatState.model_validate({"asked": {"runs_per_day": -50}})
