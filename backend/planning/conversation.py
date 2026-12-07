"""The chat as slot filling: three slots (task, runs per day, budget), filled from any message.

Every message is read for all three slots at once (extract.py or the mock does
that). What it gives is merged into what the chat already knows: a value that was
found replaces the old one, and "not found" never erases anything. Then the chat
says what it just understood and asks for the first slot that is still empty.

A slot is asked about at most MAX_ASKS times. After that, runs per day and budget
fall back to a default, and the chat says what it assumed. The task has no default:
it is asked again in new words for as long as it takes.

Once the three slots are known, one more question may come: does the agent need to
remember anything between runs? It changes the plan, so it is worth one question.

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
)

# The three slots, then the one key question ("needs_state").
Slot = Literal["task", "runs_per_day", "budget_usd", "needs_state"]
# The order the chat asks in: the task first, money last.
SLOTS: tuple[Slot, ...] = ("task", "runs_per_day", "budget_usd")
MAX_ASKS = 2
# With this many runs a day or fewer, and nothing to keep, the plan suspends after 4 idle
# minutes from the start. At 3 runs a day it keeps the usual 15, and Tailor then argues,
# with numbers, that suspending sooner is cheaper (suggest.MAX_RUNS_FOR_QUICK_SUSPEND).
MAX_RUNS_TO_QUICK_SUSPEND_BY_DEFAULT = 2


class TaskInfo(BaseModel):
    """What the task is, read from the message that described it."""

    model_config = ConfigDict(strict=True, extra="forbid")

    task_size: Literal["S", "M", "L"]
    usage: Literal["always_on", "test"]
    task_kind: Literal["reading", "scraping", "other"] = "other"


class MessageFields(BaseModel):
    """What one message says. None means the message does not say it."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    task: TaskInfo | None = None
    runs_per_day: float | None = Field(default=None, gt=0, le=MAX_RUNS_PER_DAY)
    budget_usd: float | None = Field(default=None, ge=0, le=MAX_BUDGET_USD)
    # True when the user says there is no budget ("no budget", "no limit").
    no_budget: bool = False
    # Must it keep files, a login session or a cache between runs? None: not said.
    needs_state: bool | None = None
    # Does it need a login, an API key or repo access? None: not said.
    needs_credentials: bool | None = None
    # Websites the message names, e.g. ["shop.example.com"].
    target_domains: list[Domain] = Field(default_factory=list, max_length=MAX_DOMAINS)


class ChatState(BaseModel):
    """Everything the chat knows so far. Sent by the page, so validated like any input."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    task: TaskInfo | None = None
    runs_per_day: float | None = Field(default=None, gt=0, le=MAX_RUNS_PER_DAY)
    runs_per_day_is_default: bool = False
    budget_usd: float | None = Field(default=None, ge=0, le=MAX_BUDGET_USD)
    # True when there is no budget: the user said so, or the chat gave up asking.
    no_budget: bool = False
    needs_state: bool | None = None
    needs_credentials: bool | None = None
    target_domains: list[Domain] = Field(default_factory=list, max_length=MAX_DOMAINS)
    # How many times each slot was asked about.
    asked: dict[Slot, Annotated[int, Field(ge=0, le=100)]] = Field(default_factory=dict)
    # The slot the last question was about, so a bare "30" can be read as its answer.
    pending: Slot | None = None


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
    "needs_state": ("Does your agent need to remember anything between runs (files, a login session, a cache)?",),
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
    if found.needs_state is not None:
        new.needs_state = found.needs_state
        if state.pending == "needs_state":  # said back only when it answers our question
            understood.append("it keeps state between runs" if found.needs_state else "nothing to keep between runs")
    if found.needs_credentials is not None:
        new.needs_credentials = found.needs_credentials
    for domain in found.target_domains:
        if domain not in new.target_domains and len(new.target_domains) < MAX_DOMAINS:
            new.target_domains.append(domain)

    # 2. Ask for the first empty slot, or use its default once it was asked about enough.
    for slot in SLOTS:
        if _is_filled(new, slot):
            continue
        times_asked = new.asked.get(slot, 0)
        if slot != "task" and times_asked >= MAX_ASKS:
            assumed.append(_use_default(new, slot))
            continue
        return _ask(new, slot, understood, assumed, answered_something_else=state.pending == slot and bool(understood))

    # 3. The one key question, only when nobody said, and only if the chat is already
    #    asking things: a first message with everything in it goes straight to the plan.
    needs_state_is_assumed = False
    if new.needs_state is None:
        if new.asked and "needs_state" not in new.asked:
            return _ask(new, "needs_state", understood, assumed)
        new.needs_state = False
        needs_state_is_assumed = True
        assumed.append("it needs nothing kept between runs")

    # 4. Everything is there.
    new.pending = None
    usage, quick_suspend = pick_lifetime(new.task.usage, new.runs_per_day, new.needs_state)
    fields = TaskFields(
        task_size=new.task.task_size,
        usage=usage,
        quick_suspend=quick_suspend,
        task_kind=new.task.task_kind,
        runs_per_day=new.runs_per_day,
        runs_per_day_is_default=new.runs_per_day_is_default,
        budget_usd=new.budget_usd,
        needs_state=new.needs_state,
        needs_state_is_assumed=needs_state_is_assumed,
        needs_credentials=bool(new.needs_credentials),
        target_domains=new.target_domains,
    )
    ready_text = "Here is a setup for your task; nothing is created until you press the button."
    return new, Ready(fields=fields, text=_join(_got_it(understood), _assuming(assumed), ready_text))


def pick_lifetime(asked_usage: str, runs_per_day: float, needs_state: bool) -> tuple[str, bool]:
    """(usage, quick_suspend): how the runtime lives between runs, by the defaults in
    docs/conversation-spec.md. It never shuts down by default: with idle time counted as
    free, shutting down saves nothing over suspending, and whether a shut-down runtime
    restarts for the next run is not verified.
    """
    if asked_usage == "test":
        return "test", False  # the user is only trying it out
    if needs_state:
        return "always_on", False  # suspends after the usual 15 idle minutes, keeps its state
    if runs_per_day <= MAX_RUNS_TO_QUICK_SUSPEND_BY_DEFAULT:
        return "always_on", True  # nothing to keep and few runs: suspend after 4 idle minutes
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
