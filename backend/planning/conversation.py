"""The chat as slot filling: three slots (task, runs per day, budget), filled from any message.

Every message is read for all three slots at once (extract.py or the mock does
that). What it gives is merged into what the chat already knows: a value that was
found replaces the old one, and "not found" never erases anything. Then the chat
says what it just understood and asks for the first slot that is still empty.

One push-back happens in the chat itself, before the budget is asked: a task set
to run more often than it can use. "Every morning" but 10 times a day; or more
often than its data changes, as the model judges it for any task (weather: about
hourly; news: daily; see _useful_runs). The chat names the cost of both choices and
asks once. A number answers it; anything else keeps the frequency. Either way the
plan card does not repeat it (TaskFields.runs_per_day_confirmed).

A slot is asked about at most MAX_ASKS times. After that, runs per day and budget
fall back to a default, and the chat says what it assumed. The task has no default:
it is asked again in new words for as long as it takes.

The rules are written down in docs/conversation-spec.md.

The server keeps no conversation: the page sends ChatState with each message and
gets the new one back. Pure functions here: no network, no model, no clock.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.planning.sizing import (
    DEFAULT_RUNS_PER_DAY,
    MAX_BUDGET_USD,
    MAX_DOMAINS,
    MAX_RUNS_PER_DAY,
    Domain,
    TaskFields,
    build_plan,
)

Slot = Literal["task", "runs_per_day", "budget_usd"]
# The order the chat asks in: the task first, money last.
SLOTS: tuple[Slot, ...] = ("task", "runs_per_day", "budget_usd")
MAX_ASKS = 2
# With this many runs a day or fewer, the plan suspends after 4 idle
# minutes from the start. At 3 runs a day it keeps the usual 15, and Tailor then argues,
# with numbers, that suspending sooner is cheaper (suggest.MAX_RUNS_FOR_QUICK_SUSPEND).
MAX_RUNS_TO_QUICK_SUSPEND_BY_DEFAULT = 2


# How often the information a task works on usually changes, as the model judges it
# from what it knows about the world (weather: hourly; news: daily). Fixed choices, so
# code can compare them with how often the user wants the task to run.
DataChanges = Literal["minutes", "hourly", "few_times_a_day", "daily", "weekly", "unknown"]

# The most runs a day that can still see something new, for each choice. "minutes"
# and "unknown" have no limit: Tailor does not push back on those.
USEFUL_RUNS_PER_DAY: dict[str, float] = {"hourly": 24, "few_times_a_day": 4, "daily": 1, "weekly": 1 / 7}

# A time of day the user tied the task to ("every morning"): that means once a day.
TimeOfDay = Literal["morning", "afternoon", "evening", "night"]

# The model's one-line reason is shown on the page, quoted and marked as a guess:
# kept short and plain.
MAX_REASON_CHARS = 120


class TaskInfo(BaseModel):
    """What the task is, read from the message that described it."""

    model_config = ConfigDict(strict=True, extra="forbid")

    task_size: Literal["S", "M", "L"]
    usage: Literal["always_on", "test"]
    task_kind: Literal["reading", "scraping", "other"] = "other"
    data_changes: DataChanges = "unknown"
    # The model's reason for data_changes, e.g. "Weather models publish new data about every hour."
    data_changes_reason: str = Field(default="", max_length=MAX_REASON_CHARS)


class MessageFields(BaseModel):
    """What one message says. None means the message does not say it."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    task: TaskInfo | None = None
    runs_per_day: float | None = Field(default=None, gt=0, le=MAX_RUNS_PER_DAY)
    budget_usd: float | None = Field(default=None, ge=0, le=MAX_BUDGET_USD)
    # True when the user says there is no budget ("no budget", "no limit").
    no_budget: bool = False
    # Does it need a login, an API key or repo access? None: not said.
    needs_credentials: bool | None = None
    # Websites the message names, e.g. ["shop.example.com"].
    target_domains: list[Domain] = Field(default_factory=list, max_length=MAX_DOMAINS)
    # "every morning": a time of day the task is tied to. None: not said.
    time_of_day: TimeOfDay | None = None


class ChatState(BaseModel):
    """Everything the chat knows so far. Sent by the page, so validated like any input."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    task: TaskInfo | None = None
    runs_per_day: float | None = Field(default=None, gt=0, le=MAX_RUNS_PER_DAY)
    runs_per_day_is_default: bool = False
    budget_usd: float | None = Field(default=None, ge=0, le=MAX_BUDGET_USD)
    # True when there is no budget: the user said so, or the chat gave up asking.
    no_budget: bool = False
    needs_credentials: bool | None = None
    target_domains: list[Domain] = Field(default_factory=list, max_length=MAX_DOMAINS)
    # How many times each slot was asked about.
    asked: dict[Slot, Annotated[int, Field(ge=0, le=100)]] = Field(default_factory=dict)
    # The slot the last question was about, so a bare "30" can be read as its answer.
    pending: Slot | None = None
    # A time of day the user tied the task to ("every morning"). None: not said.
    time_of_day: TimeOfDay | None = None
    # True once the chat pushed back on how often the task runs (asked once only).
    runs_challenged: bool = False
    # The frequency the push-back was about, to tell later whether the user lowered it.
    runs_challenged_at: float | None = Field(default=None, gt=0, le=MAX_RUNS_PER_DAY)


class Question(BaseModel):
    slot: Slot
    text: str


class Ready(BaseModel):
    """All slots are filled: the fields for the plan, and what to say above it."""

    fields: TaskFields
    text: str


# What the chat asks, by slot: the first time, then in other words. Runs per day and
# budget are asked at most twice. The task is asked as often as it takes, going round
# its three wordings, so the same sentence never comes twice in a row.
QUESTIONS: dict[Slot, tuple[str, ...]] = {
    "task": (
        "What should the agent actually do? One sentence is enough, "
        "for example \"Summarize my inbox every morning\".",
        "I still need the task itself. Something like \"Run our repo's tests every night\" works.",
        "Tell me the job in a few words, like \"Scrape prices from three shops daily\", "
        "or pick one of the examples below.",
    ),
    "runs_per_day": (
        "How many times a day will it run?",
        "Roughly how often, then? Something like \"twice a day\" is fine. "
        "If you are not sure, I will assume once a day.",
    ),
    "budget_usd": (
        "What is your monthly budget in US dollars? (Say \"no budget\" to skip.)",
        "A rough number is fine, like \"$20\". Or say \"no budget\".",
    ),
}

SIZE_WORDS = {"S": "a light task", "M": "a medium-sized task", "L": "a heavy task"}


def next_turn(state: ChatState, found: MessageFields) -> tuple[ChatState, Question | Ready]:
    """Merges what one message said into the state, then asks or finishes."""
    new = state.model_copy(deep=True)
    understood: list[str] = []  # what this message added, said back to the user
    assumed: list[str] = []  # defaults the chat chose, said to the user

    # 1. Merge. Only values the message actually gave; nothing is erased.
    # The task is only replaced when we asked for it (or knew none): an answer such as
    # "about 30 for this little project" must not turn a heavy task into a light one.
    if found.task is not None and (state.task is None or state.pending == "task"):
        new.task = found.task
        understood.append(SIZE_WORDS[found.task.task_size])
    if found.runs_per_day is not None:
        new.runs_per_day = found.runs_per_day
        new.runs_per_day_is_default = False
        understood.append(_times_a_day(found.runs_per_day))
    if found.budget_usd is not None:
        new.budget_usd = found.budget_usd
        new.no_budget = False
        understood.append(f"a {_dollars(found.budget_usd)} monthly budget")
    elif found.no_budget:
        new.budget_usd = None
        new.no_budget = True
        understood.append("no budget")
    if found.needs_credentials is not None:
        new.needs_credentials = found.needs_credentials
    if found.time_of_day is not None:
        new.time_of_day = found.time_of_day
    for domain in found.target_domains:
        if domain not in new.target_domains and len(new.target_domains) < MAX_DOMAINS:
            new.target_domains.append(domain)

    # 1b. The answer to the push-back on frequency: a number was merged above;
    #     anything else keeps the frequency, and says so.
    if state.pending == "runs_per_day" and state.runs_challenged and found.runs_per_day is None:
        understood.append(f"keeping {_times_a_day(new.runs_per_day)}")

    # 1c. Push back on the frequency, once, before asking for money: when it runs more
    #     often than its data changes, or more than once for "every morning".
    useful_runs, reason = _useful_runs(new)
    if useful_runs is not None:
        return _challenge_runs(new, understood, useful_runs, reason)

    # 2. Ask for the first empty slot, or use its default once it was asked about enough.
    for slot in SLOTS:
        if _is_filled(new, slot):
            continue
        times_asked = new.asked.get(slot, 0)
        if slot != "task" and times_asked >= MAX_ASKS:
            assumed.append(_use_default(new, slot))
            continue
        return _ask(new, slot, understood, assumed, answered_something_else=state.pending == slot and bool(understood))

    # 3. Everything is there.
    new.pending = None
    usage, quick_suspend = pick_lifetime(new.task.usage, new.runs_per_day)
    fields = TaskFields(
        task_size=new.task.task_size,
        usage=usage,
        quick_suspend=quick_suspend,
        task_kind=new.task.task_kind,
        runs_per_day=new.runs_per_day,
        runs_per_day_is_default=new.runs_per_day_is_default,
        runs_per_day_confirmed=new.runs_challenged,
        # Lowered after the push-back: an accepted change, like [Accept] on the card.
        runs_per_day_lowered_from=(
            new.runs_challenged_at
            if new.runs_challenged_at is not None and new.runs_per_day < new.runs_challenged_at
            else None
        ),
        budget_usd=new.budget_usd,
        needs_credentials=bool(new.needs_credentials),
        target_domains=new.target_domains,
    )
    ready_text = "Here is a setup for your task; nothing is created until you press the button."
    return new, Ready(fields=fields, text=_join(_got_it(understood), _assuming(assumed), ready_text))


def _useful_runs(state: ChatState) -> tuple[float | None, str]:
    """(fewer runs a day that would do the same job, why), or (None, "") when there is
    nothing to push back on. Only for a frequency the user gave, and only once."""
    if state.runs_challenged or state.task is None or state.runs_per_day is None or state.runs_per_day_is_default:
        return None, ""
    runs = state.runs_per_day
    # The user's own words first: "every morning" is once a day, whatever the count says.
    if state.time_of_day is not None and runs > 1:
        return 1, f'You said "every {state.time_of_day}", which sounds like once a day:'
    # Then what the model knows about the data: no point running more often than it changes.
    useful = USEFUL_RUNS_PER_DAY.get(state.task.data_changes)
    if useful is not None and runs > useful:
        reason = state.task.data_changes_reason or ""
        guess = f'Tailor\'s guess: "{reason}"' if reason else "From what the task does, its data changes less often."
        return useful, f"{guess} Running more often than that finds nothing new:"
    return None, ""


def _challenge_runs(
    state: ChatState, understood: list[str], useful_runs: float, reason: str
) -> tuple[ChatState, Question]:
    """"10 times a day? Weather data changes about every hour ... 1 run a day is about
    $0.36 a month instead of $10.24." Priced like the plan card would price it."""
    state.runs_challenged = True
    state.runs_challenged_at = state.runs_per_day
    state.pending = "runs_per_day"

    def monthly(runs: float) -> float:
        usage, quick_suspend = pick_lifetime(state.task.usage, runs)
        fields = TaskFields(task_size=state.task.task_size, usage=usage, quick_suspend=quick_suspend, runs_per_day=runs)
        return build_plan(fields).estimate.cost_per_month_usd

    runs = state.runs_per_day
    text = (
        f"{_times_a_day(runs).capitalize()}? {reason} "
        f"{_runs_label(useful_runs)} would be about {_dollars(monthly(useful_runs))} a month instead of "
        f"{_dollars(monthly(runs))}. How many runs a day do you want? (Say \"keep {runs:g}\" to keep it.)"
    )
    # The frequency is the subject of the question, so "Got it" does not repeat it.
    understood = [item for item in understood if item != _times_a_day(runs)]
    return state, Question(slot="runs_per_day", text=_join(_got_it(understood), text))


def _runs_label(runs: float) -> str:
    """24 -> "24 runs a day", 1 -> "1 run a day", 1/7 -> "1 run a week"."""
    if runs < 1:
        return "1 run a week"
    return f"{runs:g} run{'' if runs == 1 else 's'} a day"


def pick_lifetime(asked_usage: str, runs_per_day: float) -> tuple[str, bool]:
    """(usage, quick_suspend): how the runtime lives between runs, by the defaults in
    docs/conversation-spec.md. It never shuts down by default: with idle time counted as
    free, shutting down saves nothing over suspending, and whether a shut-down runtime
    restarts for the next run is not verified.
    """
    if asked_usage == "test":
        return "test", False  # the user is only trying it out
    if runs_per_day <= MAX_RUNS_TO_QUICK_SUSPEND_BY_DEFAULT:
        return "always_on", True  # few runs: suspend after 4 idle minutes (keeps its state)
    return "always_on", False


def _ask(
    state: ChatState,
    slot: Slot,
    understood: list[str],
    assumed: list[str],
    answered_something_else: bool = False,
) -> tuple[ChatState, Question]:
    """Asks about one slot, in the next wording for it, after saying what was understood.

    `answered_something_else`: we had asked about this slot and the user told us
    something else (a budget instead of the frequency). That is not an unclear
    answer, so it does not count towards MAX_ASKS.
    """
    times_asked = state.asked.get(slot, 0)
    if not answered_something_else:
        state.asked[slot] = times_asked + 1
    state.pending = slot
    wordings = QUESTIONS[slot]
    question = wordings[times_asked % len(wordings)]
    return state, Question(slot=slot, text=_join(_got_it(understood), _assuming(assumed), question))


def _is_filled(state: ChatState, slot: Slot) -> bool:
    if slot == "task":
        return state.task is not None
    if slot == "runs_per_day":
        return state.runs_per_day is not None
    return state.budget_usd is not None or state.no_budget


def _use_default(state: ChatState, slot: Slot) -> str:
    """Fills a slot with its default and returns what was assumed, for _assuming."""
    if slot == "runs_per_day":
        state.runs_per_day = DEFAULT_RUNS_PER_DAY
        state.runs_per_day_is_default = True
        return "it runs once a day"
    state.no_budget = True
    return "there is no budget"


def _assuming(assumed: list[str]) -> str:
    """All defaults in one sentence, so a message stays short:
    "I will assume it runs once a day and there is no budget; you can change that on the plan."
    """
    if not assumed:
        return ""
    listed = assumed[0] if len(assumed) == 1 else ", ".join(assumed[:-1]) + " and " + assumed[-1]
    return f"I will assume {listed}; you can change that on the plan."


def _dollars(amount: float) -> str:
    """40 -> "$40", 1000000 -> "$1,000,000", 12.5 -> "$12.50"."""
    return f"${amount:,.0f}" if amount == int(amount) else f"${amount:,.2f}"


def _got_it(understood: list[str]) -> str:
    """"Got it: a light task, 3 times a day." or "" when the message added nothing."""
    return f"Got it: {', '.join(understood)}." if understood else ""


def _times_a_day(runs: float) -> str:
    if runs == 1:
        return "once a day"
    if runs == 2:
        return "twice a day"
    count = f"{runs:g}" if runs == int(runs) else f"{runs:.2f}"
    return f"{count} times a day"


def _join(*sentences: str) -> str:
    return " ".join(sentence for sentence in sentences if sentence)
