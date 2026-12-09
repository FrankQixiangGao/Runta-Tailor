# Runta Tailor (prototype)

Budget-first setup for Runta: a runtime cut to fit the task and the budget.

A new user clicks "+ New runtime" and describes the task in a chat. Tailor asks only for
what is missing (how often it runs, the budget), shows a plan with its estimated monthly
cost, then pushes back like a tailor: one suggestion at a time, each with a specific
reason and [Accept] [Keep mine]. Once the plan is fitted, it creates the runtime with
auto-suspend set (and auto-shutdown, for a trial), does one first run (a sample task, or
a summary of the visitor's own public GitHub repo), shows the token savings Runta reported,
and lists the new runtime on the dashboard with its estimated cost per month. One click
turns the result into a short report for a manager.

**Try it: https://runta-tailor.vercel.app** (live against Runta; creating a runtime needs
an access code, see [Public demo](#public-demo-cloud-run--vercel)). Or run it locally in
mock mode, below.

It is a prototype of a step that would live inside Runta's onboarding, where the
logged-in session would replace the API key. Python (FastAPI) backend, React +
TypeScript page, plain HTTP calls to Runta's public REST API.

**Status: mock mode runs end to end. In live mode, the chat (Claude Haiku) has been run
against the real Anthropic API (2026-12-06, by hand, on real chat messages). A full live
launch has run once end to end on the public demo (2026-12-07): the runtime was created
with a 4-minute idle suspend, did its sample run, and Runta reported 5,005 of 33,864
estimated tokens saved (15%), all in about 45 seconds.**

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        Page["Page (React)<br/>chat, plan card, pop-up after Create"]
    end
    subgraph Vercel
        Static["Built page<br/>frontend/"]
    end
    subgraph "Cloud Run: tailor-api (FastAPI)"
        Chat["POST /v1/chat<br/>slot filling"]
        Plans["POST /v1/plans<br/>sizing + pricing + suggestions"]
        Launches["POST /v1/launches (202)<br/>GET /v1/launches/{id}"]
        Job["Background launch job<br/>backend/api/launches.py"]
        Cleanup["POST /v1/cleanup<br/>second line"]
    end
    Spec[["docs/conversation-spec.md<br/>the rules Tailor follows"]]
    Haiku["Claude Haiku<br/>extracts fields only"]
    GitHub["GitHub API<br/>repo is public, size"]
    Firestore[("Firestore<br/>launches, caps, runtimes to delete")]
    Runta["Runta API<br/>agent, policies, run, token savings"]
    Scheduler["Cloud Scheduler<br/>every 5 min"]

    Static --> Page
    Page --> Chat & Plans & Launches
    Chat --> Haiku
    Spec -.->|"implemented in backend/planning/"| Chat & Plans
    Launches --> GitHub
    Launches --> Firestore
    Launches --> Job --> Runta
    Job --> Firestore
    Scheduler --> Cleanup --> Runta
```

- **The page** never talks to Runta or Anthropic and never sees a key. Locally the backend
  serves it; on the public demo Vercel does, and it calls Cloud Run directly (CORS for that
  one address).
- **The rules** for what Tailor asks, assumes and suggests are written down in
  [docs/conversation-spec.md](docs/conversation-spec.md) and implemented as plain code in
  `backend/planning/` (conversation, sizing, pricing, suggest). Claude Haiku only turns a
  message into fields.
- **A launch** runs in the background: it creates the runtime, applies the plan's policies
  (and on the public demo, Runta's own auto shutdown and auto delete), does one run, and
  reads the token savings Runta reports. Each step is saved, and the page follows it.
- **Locally** the same app runs on one machine: the launches and caps are kept in memory,
  and mock mode replaces Claude and Runta with offline stand-ins.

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
   what it understood, and asks only for what is still missing. Then the plan, with no
   other questions.
4. **The plan card**: the monthly cost (big, tagged "estimate · runtime only"), what it
   saves against leaving the same size on 24/7, and whether it fits the budget. Task size,
   runs per day, lifetime and budget can be changed; the cost is recomputed at once.
5. **Fitting**: Tailor's suggestions, one at a time, at most three, with
   [Accept] [Keep mine]. "Keep mine" is final. Then "Fitted" and the Create button.
6. **After "Create runtime and do a first run"**: the token savings Runta reported, a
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

- It **creates a real, billable runtime** in your Runta account and does not delete it
  after a successful setup. Delete it in the Runta dashboard when you are done.
- If setup fails half-way, the tool asks Runta to delete the runtime and tells you whether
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
| Model provider check, create runtime, set policies, first run | Real Runta calls | In-memory fake |
| "X% fewer tokens" | Reported by Runta for this run | Canned: recorded 2026-12-05 |
| Dollar figures | Estimate | Same estimate |
| Network allowlist | Applied only to a run on a visitor's repo (GitHub and the model provider only); otherwise recommended, not applied | Same |
| Secrets | Recommended only, not applied | Same |
| Scheduling | Not included: Create does one first run (the sample task, or a summary of your public GitHub repo) | Same |

True in both modes:

- **Dollars are always estimates.** Runta's API returns no per-runtime cost, so they are
  computed from unit prices (as of 2026-12-05) times size times hours. Runtime only;
  model (token) fees are not included.
- **Task sizes are the author's estimates.** Small, Medium and Large map to memory, disk
  and minutes per run by hand-picked values (`SIZE_RULES` in
  `backend/planning/sizing.py`), not measurements.
- **The token saving covers only the model requests Runta compressed**, and Runta's own
  figures are token estimates. The first run is a fixed sample task, or, if you paste a
  public GitHub repo link in the pop-up after Create, a fixed summary task on that repo
  (`backend/runta/repos.py`). Never your own text: the task stays the one we wrote.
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

## API design

The API is small, but it is designed the way a public API would be. The principles:

1. **Versioned and self-describing.** Everything is under `/v1`, and the API describes
   itself at `/v1/docs` (OpenAPI), corrected to show the real error shape.
2. **The server keeps no conversation.** The chat's state travels with each request and
   comes back with each answer, so any server can answer any message, and a restart loses
   nothing.
3. **The client sends intent, the server decides.** The page sends only the task fields
   (typed and validated with Pydantic); the server rebuilds the plan from them, so a
   browser cannot choose sizes or policies. A repo link is checked and turned into a fixed
   task; the visitor never writes the agent's prompt.
4. **The model extracts, code decides.** Claude Haiku fills fields; every question, price
   and suggestion comes from deterministic, tested rules. The same fields always give the
   same plan.
5. **Slow work is a resource, not a long request.** Creating a runtime takes up to a few
   minutes, so `POST /v1/launches` answers `202` at once with a launch, and
   `GET /v1/launches/{id}` reports its `status` and current `step`. The page can lose its
   connection or reload and still find the launch.
6. **Retries are safe.** Every launch needs an `Idempotency-Key`. The same key returns the
   same launch (never a second billable runtime); the same key with a different plan is an
   error, not a silent second launch.
7. **One error shape, for programs and people.** Every error, FastAPI's own included, is
   `{"error": {"code", "message", "retryable"}}`, with `Retry-After` on 429. Clients act on
   `code`, never on the text, and `message` is always safe to show (no raw Runta or
   Anthropic text). The codes are listed in `backend/api/errors.py`.
8. **Secrets in headers, never in bodies or URLs.** The access code and the clean-up
   token go in `Authorization: Bearer`.
9. **Fail closed, on the server.** Cross-site calls are refused except from the one page
   that may make them; request bodies are size-limited; the public demo adds an access
   code, caps, rate limits and a kill switch, each checked before anything is created.

## Design decisions

- **The model only extracts; code decides.** Claude Haiku reads each message into a few
  fields (task, runs per day, budget, whether it needs a login, which sites). Plain rules
  decide the questions, the plan and the suggestions, so the same fields always give the
  same plan and every number is testable. No sentence written by the chat model reaches
  the page; the only model output shown is checked site names, and, after a run on a
  visitor's repo, the agent's own summary as plain text. The rules are written down in
  [docs/conversation-spec.md](docs/conversation-spec.md).
- **Slot filling, not a form.** Every message can fill any slot, nothing already said is
  forgotten, and frequency and budget are asked at most twice before a stated default
  (the task has no default: it is asked again, in new words). Once a plan is shown, change
  it with the controls on the card; a new message starts a new conversation. The server
  keeps no conversation: the page sends the state back with each message.
- **Push back with a reason, one at a time.** A plain question ("are you sure?") costs a
  turn and teaches nothing. Each suggestion names the change, its price and one reason
  the user may not know. At most three; "Keep mine" ends the topic for good.
- **Default to what the task looks like, then argue with numbers.** Two runs a day or
  fewer: always-on, suspending after 4 idle minutes. Otherwise it suspends after 15, and
  Tailor shows when suspending sooner would be cheaper: with idle time counted as free, the
  wait before suspending is what costs. Nothing shuts down by default, because shutting
  down saves nothing more and a restart for the next run is not verified.
- **Check for a model provider first.** An agent cannot run without one and the API
  cannot create one, so the user is sent to the dashboard before any time is spent.
- **Show the plan before creating anything.** Creating costs money, so it takes an
  explicit click and works once per plan.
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

https://runta-tailor.vercel.app is a public, LIVE deploy: the page on Vercel, the API on Cloud Run with
`PUBLIC_DEPLOY=1`. Creating a runtime needs an access code, launches are capped
(15 a day, 50 in total), every demo runtime is deleted 30 minutes after it is created,
and `LAUNCH_ENABLED=0` switches launches off. Steps and controls: [deploy/deploy.md](deploy/deploy.md); redeploy with `deploy/deploy.sh`.

- The API describes itself at https://tailor-api-171782391605.us-central1.run.app/v1/docs.
- Runta deletes the demo runtimes itself: each is set to auto shut down 25 minutes after it
  is set up and to auto delete 5 minutes after that. A Cloud Scheduler clean-up job stays
  as a second line for any runtime whose policies could not be set.
- Launches run as background jobs on Cloud Run and are kept in Firestore, with the
  launch caps and the list of demo runtimes to delete.
- Cloud Run keeps CPU between requests (`--no-cpu-throttling`) so a launch keeps running
  after its request is answered. A $10-a-month billing budget alert on the project
  warns if traffic ever makes that expensive.

## Keys and safety

- Keys live only in `.env` (gitignored). One function reads them (`read_settings` in
  `backend/server.py`). They never reach the browser or the log. Mock mode never opens
  `.env`. On the public demo they come from Secret Manager instead, with the access code.
- Locally the server listens on `127.0.0.1` only and rejects requests from other
  websites. The public API accepts browser calls only from the Vercel page, and creating
  a runtime only with the access code.
- Everything the page sends (task fields, chat state) is validated on the server; the
  page cannot pick sizes or policies directly.
- Raw error text from Runta or Anthropic is not logged or shown, only the HTTP status
  and error code. Unexpected errors are logged by type name only.
