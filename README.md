# Runta Tailor (prototype)

Budget-first setup for Runta: an agent cut to fit the task and the budget.

A new user clicks "+ New runtime" and describes the task in a chat. Tailor asks only for
what is missing (how often it runs, the budget), shows a plan with its estimated monthly
cost, then pushes back like a tailor: one suggestion at a time, each with a specific
reason and [Accept] [Keep mine]. Once the plan is fitted, it creates the agent with
auto-suspend set (and auto-shutdown, when the plan shuts down between runs), does one
sample run, shows the token savings Runta reported,
and lists the new runtime on the dashboard with its estimated cost per month. One click
turns the result into a short report for a manager.

It is a prototype of a step that would live inside Runta's onboarding, where the
logged-in session would replace the API key. Python (FastAPI) backend, React +
TypeScript page, plain HTTP calls to Runta's public REST API.

**Status: mock mode runs end to end. In live mode, the chat (Claude Haiku) has been run
against the real Anthropic API (2026-12-06, by hand, on real chat messages). Creating an agent through the real Runta API is written
and tested against fakes, and the calls it makes were each checked by hand on 2026-12-05,
but a full live launch from this tool has not been verified yet.**

## Quick start

Needs Python 3.11+ and Node 22.22+ (or 24.15+; the page's test tools need it).

```bash
make setup
```

```bash
make mock
```

Open http://localhost:5178. No keys, no network. What you will see:

1. **A mock Runta dashboard** for a brand-new account, clearly labelled as a mock: empty
   usage cards and "No runtimes yet. Let Tailor set up your first one".
2. **"+ New runtime" opens Tailor**, which introduces itself with three example tasks.
   Click one, or type your own.
3. **The chat fills three slots** (task, runs per day, budget) from any message, says back
   what it understood, and asks only for what is still missing. One more question may
   come: whether the agent must keep anything between runs.
4. **The plan card**: the monthly cost (big, tagged "estimate · runtime only"), what it
   saves against leaving the same size on 24/7, and whether it fits the budget. Task size,
   runs per day, lifetime and budget can be changed; the cost is recomputed at once.
5. **Fitting**: Tailor's suggestions, one at a time, at most three, with
   [Accept] [Keep mine]. "Keep mine" is final. Then "Fitted" and the Create button.
6. **After "Create agent and do a first run"**: the token savings Runta reported, a
   "Share with your manager" report, and "See it on the dashboard", where the runtime is
   listed with its estimated cost per month.

In mock mode, click the first example ("Run a small scraping script 3 times a day, budget
$40") for two rounds of pushback: suspend after 4 idle minutes instead of 15, then a
network tip (advice only). In live mode the result depends on how Claude Haiku reads the message.

Other commands (`make` lists them all):

```bash
make test
```

runs every check. `make dev` gives live reload while editing the page: run `make mock` in
another terminal first, then open the address Vite prints (http://localhost:5173).
`make mock-no-provider` shows the "add a model provider first" screen.

### Live mode

```bash
cp .env.example .env
```

Fill in `RUNTA_API_KEY` and `ANTHROPIC_API_KEY`, then:

```bash
make live
```

- It **creates a real, billable agent** in your Runta account and does not delete it
  after a successful setup. Delete it in the Runta dashboard when you are done.
- If setup fails half-way, the tool asks Runta to delete the agent and tells you whether
  that worked. If Runta never confirmed creating it, the page asks you to check the
  dashboard.
- The chat calls Claude Haiku (`claude-haiku-5-5`, change it with `ANTHROPIC_MODEL`), only
  to read fields out of each message.

## What is real, mocked, and estimated

| Part | Live mode | Mock mode |
|---|---|---|
| The dashboard around Tailor | Mock (a shell of one page) | Same mock |
| Reading each chat message into fields | Claude Haiku | Keyword rules |
| Questions, plan, sizes, policies, suggestions | Code | Same code |
| Model provider check, create agent, set policies, first run | Real Runta calls | In-memory fake |
| "X% fewer tokens" | Reported by Runta for this run | Canned: recorded 2026-12-05 |
| Dollar figures | Estimate | Same estimate |
| Network allowlist, secrets | Recommended only, not applied | Same |
| Scheduling | Not included: Create does one sample run | Same |

True in both modes:

- **Dollars are always estimates.** Runta's API returns no per-runtime cost, so they are
  computed from unit prices (as of 2026-12-05) times size times hours. Runtime only;
  model (token) fees are not included.
- **Task sizes are the author's estimates.** Small, Medium and Large map to memory, disk
  and minutes per run by hand-picked values (`SIZE_RULES` in
  `backend/planning/sizing.py`), not measurements.
- **The token saving covers only the model requests Runta compressed**, and Runta's own
  figures are token estimates. The first run is a fixed sample task, not your task.
- **Suspend and shutdown are really configured in Runta. The budget is not enforced**:
  it is a warning from this tool, because Runta has no dollar cap to enforce.
- **Memory and disk are a recommendation**, used for the estimate. Agent runtimes are
  created at Runta's defaults (2 vCPU, fixed) and this prototype does not resize them.
- **Idle time is counted as free, and the plan card says so next to the price.** Runta's
  daily billing for Dec 3-5 charged memory and disk only for the hours a runtime ran, and
  nothing while it was paused, so the estimate assumes a suspended or shut-down runtime
  costs nothing. Runta has not confirmed this. What costs money is the time the runtime
  is up: running, plus the idle wait before it suspends.
- **Unverified, and labelled so in the UI:** whether a new run wakes a suspended or
  shut-down runtime.

## Design decisions

- **The model only extracts; code decides.** Claude Haiku reads each message into a few
  fields (task, runs per day, budget, whether it keeps state or needs a login, which
  sites). Plain rules decide the questions, the plan and the suggestions, so the same
  fields always give the same plan and every number is testable. No model-written
  sentence reaches the page; the only model output shown is checked site names. The rules
  are written down in
  [docs/conversation-spec.md](docs/conversation-spec.md).
- **Slot filling, not a form.** Every message can fill any slot, nothing already said is
  forgotten, and frequency and budget are asked at most twice before a stated default
  (the task has no default: it is asked again, in new words). Once a plan is shown, change
  it with the controls on the card; a new message starts a new conversation. The server
  keeps no conversation: the page sends the state back with each message.
- **Push back with a reason, one at a time.** A plain question ("are you sure?") costs a
  turn and teaches nothing. Each suggestion names the change, its price and one reason
  the user may not know. At most three; "Keep mine" ends the topic for good.
- **Default to what the task looks like, then argue with numbers.** Few runs and nothing
  to keep: always-on, suspending after 4 idle minutes. Otherwise it suspends after 15, and
  Tailor shows when suspending sooner would be cheaper: with idle time counted as free, the
  wait before suspending is what costs. Nothing shuts down by default, because shutting
  down saves nothing more and a restart for the next run is not verified.
- **Check for a model provider first.** An agent cannot run without one and the API
  cannot create one, so the user is sent to the dashboard before any time is spent.
- **Show the plan before creating anything.** Creating costs money, so it takes an
  explicit click and works once per plan.
- **A launch is a background job the page follows.** It takes one to six minutes, too
  long to hold one HTTP request open: `POST /v1/launches` answers at once (202) with an
  id, and the page asks `GET /v1/launches/{id}` every two seconds, showing each step. A
  reload picks the launch up again. Every launch carries an `Idempotency-Key`, so a retry
  or a double click returns the same launch and can never create a second agent.
- **One error shape.** Every error is `{"error": {"code", "message", "retryable"}}`, with
  `Retry-After` on 429. The page acts on `code`, never on the text. The API describes
  itself at `/v1/docs`.
- **Auto-shutdown = one run + 30 minutes**, for the "shut down after each run" and trial
  lifetimes. It is a cutoff counted from when the runtime starts, so a fixed short value
  would cut long tasks off midway. Always-on plans suspend when idle and never shut down.
- **Built to be scanned, honest underneath.** The cost, the saving and the next button
  come first; every assumption and "not applied in this prototype" note is one click away
  under "Details & assumptions". Green is used only for the saving Runta reported; red
  only for over-budget and errors.
- **Plain HTTP, not Runta's SDK.** The SDK reference lists runtimes, files and secrets,
  but not agents, runs, model providers or token savings, which this flow needs. One way
  of calling Runta, in the form checked by hand on 2026-12-05, is easier to trust.

## Key tests

`make test` runs the backend and page tests. None touches the network. Worth
reading:

- `tests/api/test_routes.py::test_status_then_chat_then_launch`: status, chat and launch
  work end to end through the real FastAPI app (in memory), in mock mode.
- `tests/planning/test_conversation.py`: frequency given before the task is kept;
  everything in one message goes straight to the plan; unsure answers end in a stated
  default, never a loop.
- `tests/planning/test_suggest.py`: each rule fires on its own, one suggestion at a time,
  at most three, and "Keep mine" never comes back.
- `tests/runta/test_flow.py::test_deletes_the_agent_when_the_runtime_never_starts`: when
  setup fails after the agent was created, the tool asks Runta to delete it and reports
  whether Runta accepted.
- `tests/api/test_routes.py::test_rejects_requests_from_another_website`: another site
  open in the browser cannot make this server create agents.
- `tests/api/test_routes.py::test_the_same_idempotency_key_never_creates_a_second_agent`:
  a retry returns the launch that exists.
- `frontend/src/Tailor.test.tsx` "after a reload, picks up the launch that was running":
  closing the tab does not lose a launch.

## Where things live

```
backend/             Python backend
  server.py          START HERE: reads all settings, picks mock or live, starts the server
  api/               routes.py (the /v1 endpoints), launches.py (launches as background jobs),
                     errors.py (the one error shape), security.py (checks on every request),
                     public_demo.py (the public deploy's protections)
  planning/          extract.py (the one Claude call), conversation.py (what to ask next),
                     sizing.py (sizes and policies), pricing.py (prices),
                     suggest.py (Tailor's suggestions)
  runta/             client.py (one method per Runta call), flow.py (the launch steps),
                     launch_store.py and ledger.py (memory locally, Firestore on Cloud Run)
  mock.py            offline stand-ins for Claude and Runta
tests/               pytest, same folders as backend/
frontend/src/        the page: App.tsx (mock dashboard <-> Tailor), Tailor.tsx (START HERE:
                     the chat's state and steps), components/, api.ts, types.ts, format.ts,
                     styles.css
frontend/vite.config.ts  build output and the dev proxy
public/              the built page (made by `make build`, gitignored); the server serves this
docs/                conversation-spec.md: how Tailor talks, the rules the code follows
deploy/              the public demo: deploy.sh, Dockerfile, cloudbuild.yaml, deploy.md
Makefile             every command
pyproject.toml       Python dependencies; .env.example lists every local setting
```

Every source file starts with a short comment saying what it is for and why.

## Public demo (Cloud Run + Vercel)

A public, LIVE deploy: the page on Vercel, the API on Cloud Run with
`PUBLIC_DEPLOY=1`. Creating an agent needs an access code, launches are capped
(3 a day, 10 in total), every demo agent is deleted 30 minutes after it is created,
and `LAUNCH_ENABLED=0` switches launches off. Steps and controls: [deploy/deploy.md](deploy/deploy.md); redeploy with `deploy/deploy.sh`.

## Keys and safety

- Keys live only in `.env` (gitignored). One function reads them (`read_settings` in
  `backend/server.py`). They never reach the browser or the log. Mock mode never opens
  `.env`.
- The server listens on `127.0.0.1` only and rejects requests from other websites.
- Everything the page sends (task fields, chat state) is validated on the server; the
  page cannot pick sizes or policies directly.
- Raw error text from Runta or Anthropic is not logged or shown, only the HTTP status
  and error code. Unexpected errors are logged by type name only.
