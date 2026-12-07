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
    # The frequency is remembered. A reading task 3 times a day: Tailor pushes back first.
    assert turn.slot == "runs_per_day"
    assert state.runs_per_day == 3
    assert turn.text.startswith("Got it: a light task. 3 times a day? Tailor's guess:")

    state, turn = chat("3 time a day", "Summarize my inbox", "keep it")
    assert turn.slot == "budget_usd"  # asked once only: now the money
    assert state.runs_per_day == 3
    assert turn.text.startswith("Got it: keeping 3 times a day.")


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
    _, turn = chat("Summarize my inbox", "2", "keep 2", "about 30")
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


# --- After the three slots, straight to the plan ---------------------------


def test_after_the_three_slots_comes_the_plan_with_no_more_questions():
    _, turn = chat("Monitor my website uptime", "once a day", "$20")
    assert isinstance(turn, Ready)
    assert turn.text.startswith("Got it: a $20 monthly budget. Here is a setup for your task")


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


# --- Push back on the frequency, in the chat -------------------------------


def test_a_reading_task_many_times_a_day_is_pushed_back_on_before_the_budget():
    _, turn = chat("Summarize finance articles for my clients 10 times a day")
    assert turn.slot == "runs_per_day"
    # The price of each choice, as the plan card would compute it.
    assert "1 run a day would be about $" in turn.text and "a month instead of $" in turn.text
    assert 'Say "keep 10" to keep it.' in turn.text


def test_a_number_answers_the_push_back_and_the_card_does_not_repeat_it():
    _, turn = chat("Summarize finance articles for my clients 10 times a day", "1", "$20")
    assert isinstance(turn, Ready)
    assert turn.fields.runs_per_day == 1
    assert turn.fields.runs_per_day_confirmed is True


def test_keeping_the_frequency_is_respected_and_never_asked_again():
    _, turn = chat("Summarize finance articles for my clients 10 times a day", "keep it", "$20")
    assert isinstance(turn, Ready)
    assert turn.fields.runs_per_day == 10
    assert turn.fields.runs_per_day_confirmed is True


@pytest.mark.parametrize(
    "message",
    [
        "Scrape prices from three shops 10 times a day. Budget $20",  # how often prices change: unknown
        "Check stock prices 50 times a day. Budget $20",  # prices change every few minutes
        "Summarize my inbox once a day. Budget $20",  # once is already the least
    ],
)
def test_no_push_back_when_there_is_nothing_to_argue(message):
    _, turn = chat(message)
    assert isinstance(turn, Ready)
    assert turn.fields.runs_per_day_confirmed is False


def test_no_push_back_on_the_assumed_default():
    # No frequency given, asked twice, then the default of once a day: nothing to argue.
    _, turn = chat("Summarize my inbox. Budget $20", "not sure", "not sure")
    assert isinstance(turn, Ready)
    assert turn.fields.runs_per_day == 1 and turn.fields.runs_per_day_confirmed is False


def test_any_task_is_pushed_back_on_when_it_runs_more_often_than_its_data_changes():
    # Not a reading task: the model's sense of how often weather data changes does the work.
    _, turn = chat("Build a weather forecast system that runs 100 times a day")
    assert turn.slot == "runs_per_day"
    assert "Tailor's guess: \"Weather models publish new forecasts about every hour.\"" in turn.text
    assert "24 runs a day would be about $" in turn.text


def test_every_morning_but_ten_times_a_day_is_questioned():
    _, turn = chat("Summarize finance articles for my clients ten times per day, every morning")
    assert turn.slot == "runs_per_day"
    assert 'You said "every morning", which sounds like once a day: 1 run a day would be about $' in turn.text


def test_lowering_the_frequency_after_the_push_back_counts_as_an_accepted_change():
    _, turn = chat("Build a weather forecast system that updates 1000 times a day", "24 should be good", "$30")
    assert isinstance(turn, Ready)
    assert turn.fields.runs_per_day == 24
    assert turn.fields.runs_per_day_lowered_from == 1000


def test_keeping_the_frequency_is_not_an_accepted_change():
    _, turn = chat("Build a weather forecast system that updates 1000 times a day", "keep it", "$30")
    assert turn.fields.runs_per_day == 1000
    assert turn.fields.runs_per_day_lowered_from is None
