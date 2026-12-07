"""Mock mode: stand-ins for Claude and for Runta so the whole flow runs offline.

Nothing in this file touches the network. The Runta numbers are copied from the
real responses recorded in a manual API test on 2026-12-05, so the demo shows
realistic values, but they are CANNED, not measured for the current run.
"""

import re

from backend.planning.conversation import MessageFields, Slot
from backend.planning.extract import checked_message_fields
from backend.runta.flow import Timing

# Short waits so the demo still shows its steps without feeling slow.
MOCK_TIMING = Timing(poll_interval_seconds=0.2, timeout_seconds=10, savings_attempts=2)

MOCK_AGENT_ID = "00000000-0000-7000-8000-00000000m0ck"

# A message that is ONLY one of these (plus punctuation) has no task in it.
SMALL_TALK = re.compile(
    r"(hi|hello|hey|yo|hi there|hello there|good (morning|afternoon|evening)|how are you|"
    r"thanks|thank you|help|who are you|what can you do|你好|嗨|在吗)[\s!?.,。！？]*"
)

# Words that say nothing about WHAT the task is: frequency, budget, and filler.
# A message needs at least two other words to count as naming a task.
NOT_TASK_WORDS = set(
    "i i'm im it it's its a an the and or so ok okay yes yeah no not sure maybe don't dont know idea "
    "about around roughly just only is be will should can run runs time times per x day days daily "
    "twice once hourly hour every each morning night nightly evening week weekly budget month monthly "
    "dollars dollar usd limit unlimited skip".split()
)


def mock_extract(message: str, pending: Slot | None) -> MessageFields:
    """Keyword rules instead of a model, for one chat message.

    Deliberately crude: it only has to make the demo and the tests work for
    obvious inputs. `pending` is the slot the chat just asked about, so a bare
    number can be read as the answer to it.
    """
    text = message.lower()
    words = [word for word in re.findall(r"[a-z']+", text) if word not in NOT_TASK_WORDS]
    has_task = not SMALL_TALK.fullmatch(text) and len(words) >= 2

    task_size = "S"
    # \b marks a word edge, so "repo" does not match inside "report".
    # \w* allows endings: scrape, scraping, scraper.
    if re.search(r"\b(scrap\w*|scripts?|crawl\w*)\b", text):
        task_size = "M"
    if re.search(r"\b(repos?|repositor\w*|clon\w*|test suite|run tests|builds?)\b", text):
        task_size = "L"

    # Not the word "test" itself: "run the tests" describes the task, not a trial.
    usage = "test" if re.search(r"\b(try|trying|demo|experiment|prototype)\b", text) else "always_on"

    task_kind = "other"
    if re.search(r"\b(summar\w*|digest|news\w*|articles?|read|reads|reading|inbox)\b", text):
        task_kind = "reading"
    if re.search(r"\b(scrap\w*|crawl\w*)\b", text):
        task_kind = "scraping"

    # How often the data changes, by a few keywords (the model judges this from what it knows).
    data_changes, reason = "unknown", ""
    if re.search(r"\b(weather|forecasts?|flights?)\b", text):
        data_changes, reason = "hourly", "Weather models publish new forecasts about every hour."
    elif re.search(r"\b(stocks?|crypto|metrics|scores?)\b", text):
        data_changes, reason = "minutes", "Prices and metrics change every few minutes."
    elif task_kind == "reading":
        data_changes, reason = "daily", "Articles and digests usually change about once a day."

    time_of_day = None
    match = re.search(r"\b(?:every|each) (morning|afternoon|evening|night)\b", text)
    if match:
        time_of_day = match.group(1)

    # "$50" or "50 dollars"
    budget = re.search(r"\$\s*(\d+(?:\.\d+)?)", text) or re.search(r"(\d+(?:\.\d+)?)\s*(?:dollars|usd)", text)
    # "3 times a day", "3 time a day", "24 runs per day"
    runs = re.search(r"(\d+)\s*(?:times?|runs?|x)\s*(?:a|per|/)\s*day", text)
    twice = re.search(r"\btwice\b", text)
    hourly = re.search(r"\b(hourly|every hour)\b", text)
    daily = re.search(r"\b(daily|nightly|once a day|every (day|night|morning|evening))\b", text)
    # "ten times a day": the small number words people write out.
    words_runs = re.search(r"\b(two|three|four|five|six|seven|eight|nine|ten|twelve|twenty)\s+times?\s+(?:a|per)\s+day\b", text)

    budget_usd = float(budget.group(1)) if budget else None
    runs_per_day = None
    if runs:
        runs_per_day = int(runs.group(1))
    elif words_runs:
        runs_per_day = NUMBER_WORDS[words_runs.group(1)]
    elif twice:  # checked before "daily", which "twice daily" also contains
        runs_per_day = 2
    elif hourly:
        runs_per_day = 24
    elif daily:
        runs_per_day = 1

    # A bare number answers the question just asked: "30" after the budget question.
    # Only when the message gave neither, so "$20" after the frequency question is
    # read as a budget, not also as 20 runs a day.
    number = _first_number(text)
    if budget_usd is None and runs_per_day is None:
        if pending == "budget_usd":
            budget_usd = number
        if pending == "runs_per_day":
            runs_per_day = number

    needs_credentials = True if re.search(r"\b(inbox|e-?mails?|gmail|api keys?|tokens?|passwords?|logins?|repos?)\b", text) else None
    target_domains = re.findall(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|dev|co)\b", text)

    return checked_message_fields(
        {
            "has_task": has_task,
            "task_size": task_size,
            "usage": usage,
            "task_kind": task_kind,
            "data_changes": data_changes,
            "data_changes_reason": reason,
            "time_of_day": time_of_day,
            "runs_per_day": runs_per_day,
            "budget_usd": budget_usd,
            "no_budget": bool(re.search(r"\bno (budget|limit)\b|\bunlimited\b", text)),
            "needs_credentials": needs_credentials,
            "target_domains": target_domains,
        }
    )


NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "twenty": 20}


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
        self._prompt = ""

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
        self._prompt = prompt
        return {"id": "mock-run", "status": "queued"}

    def get_run(self, agent_id: str, run_id: str) -> dict:
        self._run_checks += 1
        if self._run_checks > 1:
            if self._prompt and "git clone" in self._prompt:
                # A visitor's repo: there is no real agent here, so say so in the "summary".
                return {"id": run_id, "status": "finished", "result": "(Mock mode: no real agent read this repo.)"}
            # What the recorded run replied: the number of objects in the printed array.
            return {"id": run_id, "status": "finished", "result": "200"}
        return {"id": run_id, "status": "running"}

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
