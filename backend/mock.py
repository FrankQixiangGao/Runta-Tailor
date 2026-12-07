"""Mock mode: stand-ins for Claude and for Runta so the whole flow runs offline.

Nothing in this file touches the network. The Runta numbers are copied from the
real responses recorded in a manual API test on 2026-12-05, so the demo shows
realistic values, but they are CANNED, not measured for the current run.
"""

import re

from backend.planning.extract import NoTaskError, checked_fields
from backend.planning.sizing import TaskFields
from backend.runta.flow import Timing

# Short waits so the demo still shows its steps without feeling slow.
MOCK_TIMING = Timing(poll_interval_seconds=0.2, timeout_seconds=10, savings_attempts=2)

MOCK_AGENT_ID = "00000000-0000-7000-8000-00000000m0ck"

# A message that is ONLY one of these (plus punctuation) has no task in it.
SMALL_TALK = re.compile(
    r"(hi|hello|hey|yo|hi there|hello there|good (morning|afternoon|evening)|how are you|"
    r"thanks|thank you|help|who are you|what can you do|你好|嗨|在吗)[\s!?.,。！？]*"
)


def mock_extract(description: str, answers: dict[str, str]) -> TaskFields:
    """Keyword rules instead of a model.

    Deliberately crude: it only has to make the demo and the tests work for
    obvious inputs. Raises NoTaskError for a plain greeting such as "Hi".
    """
    text = description.lower()
    if SMALL_TALK.fullmatch(text):
        raise NoTaskError()

    task_size = "S"
    # \b marks a word edge, so "repo" does not match inside "report".
    # \w* allows endings: scrape, scraping, scraper.
    if re.search(r"\b(scrap\w*|scripts?|crawl\w*)\b", text):
        task_size = "M"
    if re.search(r"\b(repos?|repositor\w*|clon\w*|test suite|run tests|builds?)\b", text):
        task_size = "L"

    # Not the word "test" itself: "run the tests" describes the task, not a trial.
    usage = "test" if re.search(r"\b(try|trying|demo|experiment|prototype)\b", text) else "always_on"

    # "$50" or "50 dollars"
    budget = re.search(r"\$\s*(\d+(?:\.\d+)?)", text) or re.search(r"(\d+(?:\.\d+)?)\s*(?:dollars|usd)", text)
    # "3 times a day", "24 runs per day"
    runs = re.search(r"(\d+)\s*(?:times|runs|x)\s*(?:a|per|/)\s*day", text)
    twice = re.search(r"\btwice (daily|a day|per day)\b", text)
    hourly = re.search(r"\b(hourly|every hour)\b", text)
    daily = re.search(r"\b(daily|nightly|every (day|night|morning|evening))\b", text)

    budget_usd = float(budget.group(1)) if budget else None
    runs_per_day = None
    if runs:
        runs_per_day = int(runs.group(1))
    elif twice:  # checked before "daily", which "twice daily" also contains
        runs_per_day = 2
    elif hourly:
        runs_per_day = 24
    elif daily:
        runs_per_day = 1

    # A follow-up answer wins: take the first number in it ("30", "about $30", "3 times").
    # An answer with no number ("no budget", "not sure") leaves the field empty.
    if "budget_usd" in answers:
        budget_usd = _first_number(answers["budget_usd"])
    if "runs_per_day" in answers:
        runs_per_day = _first_number(answers["runs_per_day"])

    return checked_fields(
        {"task_size": task_size, "usage": usage, "budget_usd": budget_usd, "runs_per_day": runs_per_day}
    )


def _first_number(text: str) -> float | None:
    match = re.search(r"\d+(?:\.\d+)?", text)
    return float(match.group()) if match else None


class MockRunta:
    """An in-memory fake with the same methods as RuntaClient.

    `has_provider=False` lets the demo and tests show the "add a model provider
    first" screen.
    """

    def __init__(self, has_provider: bool = True):
        self._has_provider = has_provider
        # The runtime starts with the expensive defaults a real fresh agent had on 2026-12-05.
        self._idle_policy = {"mode": "disabled"}
        self._auto_shutdown_policy = {"mode": "disabled"}
        self._revision = 2
        self._runtime_checks = 0
        self._run_checks = 0

    def list_model_providers(self) -> list[dict]:
        if not self._has_provider:
            return []
        return [{"id": "mock-provider", "display_name": "Mock provider"}]

    def create_agent(self, name: str, model_provider_id: str) -> dict:
        return {"id": MOCK_AGENT_ID, "runtime_id": MOCK_AGENT_ID, "name": name, "status": "pending"}

    def get_runtime(self, runtime_id: str) -> dict:
        # "creating" on the first check, "running" after, like the real thing.
        self._runtime_checks += 1
        return self._runtime("running" if self._runtime_checks > 1 else "creating")

    def patch_runtime_policy(self, runtime_id: str, expected_revision: int, patch: dict) -> dict:
        self._idle_policy = patch.get("idle_policy", self._idle_policy)
        self._auto_shutdown_policy = patch.get("auto_shutdown_policy", self._auto_shutdown_policy)
        self._revision += 1
        return self._runtime("running")

    def create_run(self, agent_id: str, prompt: str) -> dict:
        return {"id": "mock-run", "status": "queued"}

    def get_run(self, agent_id: str, run_id: str) -> dict:
        self._run_checks += 1
        return {"id": run_id, "status": "finished" if self._run_checks > 1 else "running"}

    def get_token_savings(self, runtime_id: str) -> dict:
        # The savings event recorded on 2026-12-05: 5,005 of 33,864 tokens (about 15%).
        return {
            "events": [{"estimated_tokens_before": 33864, "estimated_tokens_after": 28859, "saved_estimated_tokens": 5005}],
            "summary": {"applied_events": 1, "saved_estimated_tokens": 5005},
        }

    def delete_agent(self, agent_id: str) -> None:
        pass

    def _runtime(self, status: str) -> dict:
        return {
            "id": MOCK_AGENT_ID,
            "status": status,
            "revision": self._revision,
            "idle_policy": self._idle_policy,
            "auto_shutdown_policy": self._auto_shutdown_policy,
        }
