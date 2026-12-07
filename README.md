# Runta Tailor (prototype)

Budget-first setup for Runta: an agent cut to fit the task and the budget.

You describe a task in a chat. The tool asks for anything missing (budget, how often it
runs), sizes an agent, sets auto-suspend and auto-shutdown, does one run, and shows the
token savings Runta reported plus an estimated monthly cost against your budget. One
click turns that into a short report for a manager.

It is a prototype of a step that would live inside Runta's onboarding, where the
logged-in session would replace the API key. Python (FastAPI) backend, React +
TypeScript page.

**Status: mock mode runs end to end. Live mode is written and tested against fakes, but
has never been run against the real Runta or Anthropic APIs.**

## Quick start

Needs Python 3.11+ and Node 20+.

```bash
make setup
```

```bash
make mock
```

Open http://localhost:5178. No keys, no network. What you will see:

1. Tailor introduces itself, with three example tasks. Pick one, or type your own.
2. Tailor reads every message for the task, how often it runs and the budget, keeps what it
   has, says back what it understood and asks for what is missing. Then a plan card. Every setting on the card can be
   changed, and the estimate is recomputed at once.
3. When a rule fires, "Tailor suggests" next to the plan: what you asked for and its cost,
   Tailor's setup and its cost, and why. "Use Tailor's suggestion" or "Keep mine".
4. After "Create agent and do a first run": the savings, the monthly estimate, and a
   "Share with your manager" report.

Other commands (`make` lists them all): `make test` runs every check, `make dev` gives
live reload while editing the page, `make mock-no-provider` shows the "add a model
provider first" screen.

Live mode: `cp .env.example .env`, fill in the two keys, then `make live`.

- It **creates a real, billable agent** in your Runta account and never deletes it after
  a successful setup. Delete it in the Runta dashboard when you are done.
- If setup fails half-way, the tool asks Runta to delete the agent and tells you whether
  that worked. If Runta never confirmed creating it, the page asks you to check the
  dashboard.

## What is real, mocked, and estimated

| Part | Live mode | Mock mode |
|---|---|---|
| Reading the chat | Claude Haiku fills 4 fields | Keyword rules |
| Follow-up questions; size, suspend and shutdown rules | Code | Same code |
| Model provider check, create agent, set policies, first run | Real Runta calls | In-memory fake |
| "X% fewer tokens" | Reported by Runta for this run | Canned: recorded 2026-12-05 |
| Dollar figures | Estimate | Same estimate |

True in both modes:

- **Dollars are always estimates.** Runta's API returns no per-runtime cost, so they are
  computed from unit prices (as of 2026-12-05). Runtime only; model token fees excluded.
- **The token saving covers only the model requests Runta compressed**, and Runta's own
  figures are token estimates. The first run is a fixed sample task, not your task.
- **Suspend and shutdown are really configured in Runta. The budget cap is not**: it is
  a warning from this tool, because Runta has no dollar cap to enforce.
- **Memory and disk are a recommendation**, used for the estimate. Runta creates agent
  runtimes at fixed defaults and this prototype does not resize them.
- **Unverified, and labelled so in the UI:** what Runta bills while a runtime is
  suspended or shut down, and whether a new run wakes a suspended or shut-down runtime.

## Design decisions

- **The model only extracts; code decides.** Claude Haiku reads each message into a few
  fields (task, runs per day, budget, whether it keeps state or needs a login, which sites).
  Plain rules decide the questions, the plan and the suggestions, so the same input always
  gives the same plan and every number is testable. The rules are written down in
  [docs/conversation-spec.md](docs/conversation-spec.md).
- **Tailor pushes back with a reason, not a question.** Fixed rules in
  `backend/planning/suggest.py`: at most one cost suggestion (idle time, over budget, more
  runs than needed) plus at most one safety tip (network, secrets). The user picks with one
  click, and can always keep their own setup or switch back.
- **Questions are fixed text in code** (`backend/planning/conversation.py`), one at a time,
  each slot at most twice before a stated default. No model-written text reaches the page,
  and what the user types never reaches the agent.
- **Check for a model provider first.** An agent cannot run without one and the API
  cannot create one, so the user is sent to the dashboard before any time is spent.
- **Show the plan before creating anything.** Launching costs money, so it takes an
  explicit click, works once per plan, and only one launch runs at a time.
- **Auto-shutdown = one run + 30 minutes.** It is a cutoff counted from when the runtime
  starts, so a fixed short value would cut long tasks off midway.
- **Estimates are labelled as estimates, and the measured number stands alone.** Green is
  used only for the saving Runta reported; red only for over-budget.
- **Plain HTTP, not Runta's SDK.** The SDK reference lists runtimes, files and secrets,
  but not agents, runs, model providers or token savings, which this flow needs. One way
  of calling Runta, in the form checked by hand on 2026-12-05, is easier to trust.

## Key tests

`make test` runs 85 backend tests and 15 page tests. None touches the network. Five
worth reading:

- `tests/api/test_routes.py::test_status_then_chat_then_launch`: the whole flow works
  end to end through the real web server, in mock mode.
- `tests/runta/test_flow.py::test_deletes_the_agent_when_the_runtime_never_starts`: a
  failed setup never leaves a billable agent without a suspend policy.
- `tests/planning/test_sizing.py::test_shutdown_cutoff_leaves_room_for_a_whole_run_plus_30_minutes`:
  the shutdown rule cannot kill a task of any size.
- `tests/api/test_routes.py::test_rejects_requests_from_another_website`: another site
  open in the browser cannot make this server create agents.
- `frontend/src/App.test.tsx` "lets a plan be launched only once": a double click cannot
  create two agents.

## Where things live

```
backend/             Python backend
  server.py          START HERE: reads all settings, picks mock or live, starts the server
  api/               routes.py (the 4 endpoints) and security.py (checks on every request)
  planning/          extract.py (the one Claude call), sizing.py (rules), pricing.py (prices),
                     conversation.py (what to ask next), suggest.py (Tailor's suggestion)
docs/                conversation-spec.md: how Tailor talks, the rules the code follows
  runta/             client.py (one method per Runta call), flow.py (the launch steps)
  mock.py            offline stand-ins for Claude and Runta
tests/               pytest, same folders as backend/
frontend/src/        the page: App.tsx (START HERE: state and steps), components/,
                     api.ts, types.ts, format.ts, styles.css
Makefile             every command
pyproject.toml       Python dependencies; .env.example lists every setting
```

Every source file starts with a short comment saying what it is for and why.

## Keys and safety

- Keys live only in `.env` (gitignored). One function reads them (`read_settings` in
  `backend/server.py`). They never reach the browser or the log. Mock mode never opens
  `.env`.
- The server listens on `127.0.0.1` only and rejects requests from other websites.
- Raw error text from Runta or Anthropic is not logged or shown, only the HTTP status
  and error code. Unexpected errors are logged by type name only.
