"""The mock's keyword rules. Crude on purpose, but they should not misread plain words."""

import pytest

from backend.mock import mock_extract


@pytest.mark.parametrize(
    ("description", "expected_size"),
    [
        ("Email me a weekly report", "S"),  # "report" contains "repo" but is not a repo
        ("Describe my inbox", "S"),  # "describe" contains "scri" but is not a script
        ("Run a scraping script", "M"),
        ("Clone our repository and run tests", "L"),
    ],
)
def test_keywords_match_whole_words_only(description, expected_size):
    assert mock_extract(description, None).task.task_size == expected_size


@pytest.mark.parametrize(
    ("description", "expected_runs"),
    [
        ("Summarize my inbox twice daily", 2),
        ("Summarize my inbox twice a day", 2),
        ("Summarize my inbox every night", 1),
        ("Summarize my inbox every hour", 24),
        ("Summarize my inbox 5 times a day", 5),
    ],
)
def test_reads_how_often_it_runs(description, expected_runs):
    assert mock_extract(description, None).runs_per_day == expected_runs


@pytest.mark.parametrize(
    ("description", "expected_kind"),
    [
        ("Summarize my inbox every morning", "reading"),
        ("Scrape prices from 3 shops daily", "scraping"),
        ("Clone our repo and run the tests", "other"),
        ("Send emails when the build is ready", "other"),  # "ready" is not "read"
    ],
)
def test_reads_what_kind_of_task_it_is(description, expected_kind):
    assert mock_extract(description, None).task.task_kind == expected_kind


def test_the_three_example_tasks_read_as_intended():
    # The chips on the page and the examples in Tailor's introduction.
    scraping = mock_extract("Run a small scraping script 3 times a day, budget $40", None)
    assert (scraping.task.task_size, scraping.task.usage, scraping.runs_per_day, scraping.budget_usd) == ("M", "always_on", 3, 40)
    assert scraping.task.task_kind == "scraping"
    assert mock_extract("Summarize my inbox every morning", None).task.task_kind == "reading"
    assert mock_extract("Run our repo's tests every night", None).task.task_size == "L"


@pytest.mark.parametrize("message", ["3 time a day", "I'm not sure", "about 30", "no budget", "twice, so 2", "Hi"])
def test_a_message_with_only_a_frequency_a_budget_or_filler_names_no_task(message):
    assert mock_extract(message, None).task is None
