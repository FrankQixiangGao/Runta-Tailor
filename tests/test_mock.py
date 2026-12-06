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
    assert mock_extract(description, {}).task_size == expected_size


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
    fields = mock_extract(description, {})
    assert (fields.runs_per_day, fields.runs_per_day_is_default) == (expected_runs, False)
