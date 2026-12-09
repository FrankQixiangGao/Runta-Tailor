"""The FastAPI app: serves the built page (locally) and the JSON API under /v1.

    GET  /v1/status            what the page needs to start (mock mode, public demo rules)
    POST /v1/chat              one chat turn
    POST /v1/plans             recompute a plan after the user changes a setting
    POST /v1/launches          start "create agent and do a first run" (202, see launches.py)
    GET  /v1/launches/{id}     how that launch is doing
    POST /v1/cleanup           public demo only: delete demo agents Runta did not delete itself
    GET  /v1/docs              the API described and clickable (OpenAPI)

Every error has one shape, described in errors.py.

Security notes (the server can create billable resources, so these matter):
- Locally it listens on 127.0.0.1 only (see server.py), so nothing else on the network can reach it.
- API keys stay in this process. No response ever contains one.
- API calls must come from our own page (see security.py): locally, addressed to
  localhost from the page it serves; on the public demo, from the Vercel page.
  That stops another website open in the browser from calling it.
- Request bodies are size-limited and every field is validated before use.
- A launch needs an Idempotency-Key, so a retry or a double click cannot create two agents.
- The public deploy (config.public_demo, see public_demo.py) adds an access code for
  launches, launch caps, rate limits, a kill switch and a clean-up job that
  deletes every demo agent after a while.
- Raw error text from Runta or Anthropic is never logged or sent to the browser:
  only the HTTP status and error code are kept.
- An unexpected error is logged by its type name only (no traceback, no message),
  because both can contain what the user typed.
"""

import logging
import threading
from collections.abc import Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.api import security
from backend.api.errors import ApiError
from backend.api.launches import Launcher
from backend.api.public_demo import PublicDemo, Refusal, secret_matches, visitor_id
from backend.planning import pricing
from backend.planning.conversation import ChatState, MessageFields, Ready, Slot, next_turn
from backend.planning.extract import GREETING, ExtractionError, ModelUnavailableError
from backend.planning.sizing import TaskFields, build_plan
from backend.planning.suggest import MAX_SUGGESTIONS, Topic, suggest
from backend.runta import flow
from backend.runta.client import RuntaApiError
from backend.runta.launch_store import Launch, LaunchStore, MemoryLaunchStore
from backend.runta.repos import Repo, RepoChecker, RepoProblem, check_on_github, parse_repo_url

log = logging.getLogger("backend")

MAX_MESSAGE_CHARS = 2000

# The page is built by `npm run build` in frontend/ into this folder.
PUBLIC_DIR = Path(__file__).parent.parent.parent / "public"
# The only files the server will ever send. A fixed list means no path tricks.
STATIC_FILES = {
    "/": ("index.html", "text/html"),
    "/assets/app.js": ("assets/app.js", "text/javascript"),
    "/assets/app.css": ("assets/app.css", "text/css"),
}
# The API description pages: read-only, opened straight in a browser tab.
DOCS_PATHS = ("/v1/docs", "/v1/openapi.json")
# How long a stopping server lets running launches finish. Cloud Run allows 10 s.
SHUTDOWN_GRACE_SECONDS = 8


def run_in_thread(job: Callable[[], None]) -> None:
    threading.Thread(target=job, daemon=True).start()


@dataclass(frozen=True)
class AppConfig:
    mock_mode: bool
    # Makes a Runta client. A function, so mock mode gets a fresh fake for each launch.
    create_runta: Callable[[], flow.RuntaApi]
    # Reads one chat message (and the slot just asked about): the Claude extractor or the mock one.
    extract: Callable[[str, Slot | None], MessageFields]
    timing: flow.Timing
    # Where to send the user to add a model provider.
    dashboard_url: str
    # Set only for the public deploy (Cloud Run). None when running on your own machine.
    public_demo: PublicDemo | None = None
    # Where launches are kept: Firestore on Cloud Run, memory otherwise.
    launch_store: LaunchStore | None = None
    # Checks a visitor's repo link with GitHub. Mock mode and tests use a stand-in.
    check_repo: RepoChecker = check_on_github
    # How a launch runs without holding up its request. Tests run it on the spot.
    run_in_background: Callable[[Callable[[], None]], None] = run_in_thread
    # The clock, so tests can move time forward. Always UTC.
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)


# ----- Request bodies -----


class ChatRequest(BaseModel):
    message: str
    # What the chat knew before this message, as the page got it from the last reply.
    state: ChatState = ChatState()


class PlanRequest(BaseModel):
    fields: TaskFields
    # The suggestion topics the user already answered.
    answered: list[Topic] = Field(default_factory=list, max_length=MAX_SUGGESTIONS)


class LaunchRequest(BaseModel):
    # The page sends back the fields; the server rebuilds the plan from them itself.
    fields: TaskFields
    # Optional: a public GitHub repo for the first run to work on, instead of the sample task.
    repo_url: str | None = Field(default=None, max_length=300)


class ErrorBody(BaseModel):
    code: str
    message: str
    retryable: bool


class ErrorResponse(BaseModel):
    """Every error, from every endpoint. The codes are listed in backend/api/errors.py."""

    error: ErrorBody


IdempotencyKey = Annotated[
    str | None,
    Header(description="Made up by the client once per launch (a UUID). The same key returns the same launch."),
]
Authorization = Annotated[str | None, Header(description="Public demo only: `Bearer <access code>`.")]


def create_app(config: AppConfig) -> FastAPI:
    public_demo = config.public_demo

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        # The server is stopping: give running launches a moment, then record the rest.
        await run_in_threadpool(launcher.shutdown, SHUTDOWN_GRACE_SECONDS)

    app = FastAPI(
        title="Runta Tailor API",
        version="1",
        docs_url="/v1/docs",
        openapi_url="/v1/openapi.json",
        redoc_url=None,
        lifespan=lifespan,
    )
    launcher = Launcher(
        store=config.launch_store or MemoryLaunchStore(),
        create_runta=config.create_runta,
        timing=config.timing,
        now=config.now,
        run_in_background=config.run_in_background,
        on_agent_created=_ledger_writer(public_demo) if public_demo else lambda agent_id, created_at: None,
        policy_overrides=public_demo.runta_policies() if public_demo else None,
    )

    # ----- Checks that run before every request -----

    @app.middleware("http")
    async def reject_unsafe_requests(request: Request, call_next):
        path = request.url.path
        # On Cloud Run the Host is the service's own web address, not localhost.
        if public_demo is None and not security.is_addressed_to_localhost(request):
            return ApiError(403, "forbidden", "Forbidden").response()
        allowed_origin = public_demo.allowed_origin if public_demo else None
        is_api = path.startswith("/v1/") and path not in DOCS_PATHS
        if is_api and not security.is_from_our_page(request, allowed_origin):
            return ApiError(403, "forbidden", "Forbidden").response()
        if request.method == "POST" and not security.has_small_body(request):
            return ApiError(413, "request_too_large", "Request too large.").response()
        try:
            return await call_next(request)
        except Exception as error:
            # A bug or something we did not plan for. Catching it here, rather than
            # letting it reach uvicorn, keeps the full traceback out of the log.
            log.error("Unexpected error: %s", type(error).__name__)
            return ApiError(500, "internal_error", "Something went wrong on the server.").response()

    if public_demo:
        # The page on Vercel is another site, so the browser asks before each call
        # ("CORS"). Only the Vercel address gets a yes. Added after the check above,
        # so it runs first and answers the browser's question itself.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[public_demo.allowed_origin],
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "Authorization", "Idempotency-Key"],
            expose_headers=["Retry-After"],
        )

    # ----- How errors become responses -----

    @app.exception_handler(ApiError)
    async def on_api_error(request: Request, error: ApiError):
        return error.response()

    @app.exception_handler(RequestValidationError)
    async def on_invalid_request(request: Request, error: RequestValidationError):
        # FastAPI's default answer repeats the bad input back. Keep it short instead.
        return ApiError(400, "invalid_request", "Invalid request.").response()

    @app.exception_handler(StarletteHTTPException)
    async def on_http_error(request: Request, error: StarletteHTTPException):
        # FastAPI's own answers (no such path, wrong method) in the same shape as ours.
        if error.status_code == 404:
            return ApiError(404, "route_not_found", "No such endpoint.").response()
        if error.status_code == 405:
            return ApiError(405, "method_not_allowed", "This endpoint does not take that method.").response()
        return ApiError(error.status_code, "invalid_request", "Invalid request.").response()

    app.openapi = lambda: _openapi_schema(app)

    # ----- The page (locally; on the public demo Vercel serves it) -----

    def send_static_file(request: Request):
        filename, media_type = STATIC_FILES[request.url.path]
        return FileResponse(PUBLIC_DIR / filename, media_type=media_type, headers={"Cache-Control": "no-store"})

    if public_demo is None:
        for url_path in STATIC_FILES:
            app.add_api_route(url_path, send_static_file, methods=["GET"], include_in_schema=False)

    # ----- The API -----
    # These are plain `def` functions (not `async def`), so FastAPI runs each one in
    # a worker thread, and a slow call to Runta or Claude does not block the others.

    @app.get("/v1/status")
    def status() -> dict:
        """What the page needs before the chat starts: mock mode, whether Runta has a
        model provider, and on the public demo, its rules."""
        try:
            providers = config.create_runta().list_model_providers()
        except (RuntaApiError, httpx.HTTPError) as error:
            raise ApiError(
                502, "runta_unavailable", f"Could not check your Runta account: {_describe(error)}.", retryable=True
            )
        return {
            "mock_mode": config.mock_mode,
            "provider_ready": len(providers) > 0,
            "dashboard_url": config.dashboard_url,
            "prices_as_of": pricing.PRICES_AS_OF,
            # Where the "idle time is free" assumption comes from, shown next to the estimate.
            "idle_billing_note": pricing.IDLE_BILLING_SOURCE,
            # Tailor introduces itself with this before the user types anything.
            "greeting": GREETING,
            # Only on the public demo: what the page must tell the visitor before "Create".
            "public_demo": _public_status(public_demo, config.now()) if public_demo else None,
        }

    @app.post("/v1/chat")
    def chat(body: ChatRequest, request: Request) -> dict:
        """One chat turn: a question about the first missing slot, or the finished plan.

        The server keeps no conversation. The page sends what the chat knew so far
        (`state`) with each message and keeps the `state` it gets back. Creates
        nothing in Runta. See backend/planning/conversation.py.
        """
        message = body.message.strip()
        if not message:
            raise ApiError(400, "message_empty", "Please write a message.")
        if len(message) > MAX_MESSAGE_CHARS:
            raise ApiError(400, "message_too_long", f"Please keep the message under {MAX_MESSAGE_CHARS} characters.")
        if public_demo:
            # Each message is a paid call to Claude, so the public demo limits them.
            _refuse_if_limited(public_demo.chat_limit.refusal(_visitor(request)))

        try:
            found = config.extract(message, body.state.pending)
        except ExtractionError as error:
            raise ApiError(422, "message_unreadable", str(error))
        except ModelUnavailableError as error:
            log.error("Extraction failed: %s", error)
            raise ApiError(
                502, "model_unavailable", "Could not read your message right now. Please try again.", retryable=True
            )

        state, turn = next_turn(body.state, found)
        if isinstance(turn, Ready):
            # A plan ends this conversation: the next message starts a new one.
            return {"text": turn.text, **_plan_and_suggestion(turn.fields), "state": ChatState()}
        return {"question": turn, "state": state}

    @app.post("/v1/plans")
    def compute_plan(body: PlanRequest) -> dict:
        """The plan, and Tailor's next suggestion, for these fields: after the user
        changes a setting on the plan card or answers a suggestion.

        Pure math on validated fields: creates nothing in Runta, calls no model.
        """
        return _plan_and_suggestion(body.fields, body.answered)

    @app.post("/v1/launches", status_code=202)
    def start_launch(
        body: LaunchRequest,
        request: Request,
        idempotency_key: IdempotencyKey = None,
        authorization: Authorization = None,
    ) -> Launch:
        """Starts creating the agent and its first run, and answers at once with the
        launch. Ask GET /v1/launches/{id} for progress until it has ended."""
        if public_demo:
            _check_public_launch(public_demo, _bearer(authorization), _visitor(request))
        if not idempotency_key or not 8 <= len(idempotency_key) <= 200:
            raise ApiError(400, "idempotency_key_missing", "Send an Idempotency-Key header (8 to 200 characters).")

        repo = _repo_or_refusal(lambda: parse_repo_url(body.repo_url)) if body.repo_url and body.repo_url.strip() else None

        def before_new_launch() -> None:
            if public_demo:
                _reserve_public_launch(public_demo, config.now())

        # GitHub's check runs inside start(), only for a new launch, before anything is counted or created.
        return launcher.start(
            body.fields,
            idempotency_key,
            before_new_launch,
            repo,
            check_repo=lambda repo: _repo_or_refusal(lambda: config.check_repo(repo)),
        )

    @app.get("/v1/launches/{launch_id}")
    def get_launch(launch_id: str) -> Launch:
        """How a launch is doing: `status` is running (see `step`), succeeded (see
        `result`) or failed (see `error`)."""
        return launcher.get(launch_id)

    @app.post("/v1/cleanup", include_in_schema=False)
    def cleanup(authorization: Authorization = None) -> dict:
        """Public demo only: deletes the demo agents created `delete_after` ago or more.

        The second line: Runta deletes each demo agent itself (see public_demo.py,
        runta_policies); this catches one whose policies could not be set. An agent
        Runta already deleted answers 404 here and is simply crossed off.
        Called every few minutes by Cloud Scheduler, which sends the clean-up token.
        Not by a timer in this server, because Cloud Run stops the server whenever
        nobody is using the page, and a timer would stop with it.
        An agent that cannot be deleted now stays on the list for the next call.
        """
        if public_demo is None:
            raise ApiError(404, "not_found", "Not found.")
        if not secret_matches(_bearer(authorization), public_demo.cleanup_token):
            raise ApiError(403, "forbidden", "Forbidden")

        runta = config.create_runta()
        deleted, failed = 0, 0
        for agent_id in public_demo.ledger.agents_due(config.now(), public_demo.delete_after):
            try:
                runta.delete_agent(agent_id)
            except RuntaApiError as error:
                if error.status != 404:  # 404: already gone, which is what we want
                    log.error("Clean-up could not delete an agent: %s", error.safe_summary())
                    failed += 1
                    continue
            except httpx.HTTPError as error:
                log.error("Clean-up could not reach Runta: %s", type(error).__name__)
                failed += 1
                continue
            public_demo.ledger.mark_deleted(agent_id)
            deleted += 1
        return {"deleted": deleted, "failed": failed}

    return app


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _openapi_schema(app: FastAPI) -> dict:
    """The schema /v1/docs shows, corrected to say what the code really does:
    errors are ErrorResponse (400, never FastAPI's 422), and POST /v1/launches
    needs its Idempotency-Key (checked in the route, to give a clearer error)."""
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
    schema["components"]["schemas"].pop("HTTPValidationError", None)
    schema["components"]["schemas"].pop("ValidationError", None)
    error_schema = ErrorResponse.model_json_schema(ref_template="#/components/schemas/{model}")
    schema["components"]["schemas"].update(error_schema.pop("$defs"))
    schema["components"]["schemas"]["ErrorResponse"] = error_schema
    error = {
        "description": "An error: see `code`. A 429 carries Retry-After (seconds).",
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}},
    }
    for path in schema["paths"].values():
        for operation in path.values():
            operation["responses"].pop("422", None)
            operation["responses"]["default"] = error
            for parameter in operation.get("parameters", []):
                if parameter["name"] == "idempotency-key":
                    parameter["required"] = True
    app.openapi_schema = schema
    return schema


def _plan_and_suggestion(fields: TaskFields, answered: Sequence[str] = ()) -> dict:
    """The plan for these fields, and Tailor's next suggestion (None when the plan is fitted)."""
    return {"plan": build_plan(fields), "suggestion": suggest(fields, answered)}


def _repo_or_refusal(get_repo: Callable[[], Repo]) -> Repo:
    """Runs a repo step (parsing the link, or GitHub's check), turning a problem into an ApiError."""
    try:
        return get_repo()
    except RepoProblem as problem:
        status = {
            "repo_url_invalid": 400,
            "repo_not_found": 404,
            "repo_too_large": 422,
            "github_rate_limited": 429,
        }.get(problem.code, 502)
        raise ApiError(status, problem.code, str(problem), retryable=problem.code == "github_unavailable")


def _visitor(request: Request) -> str:
    return visitor_id(request.headers.get("x-forwarded-for"), request.client.host if request.client else None)


def _bearer(authorization: str | None) -> str | None:
    """The secret in "Authorization: Bearer <secret>", or None."""
    if authorization and authorization.startswith("Bearer "):
        return authorization.removeprefix("Bearer ").strip()
    return None


def _refuse_if_limited(refusal: Refusal | None) -> None:
    if refusal:
        raise ApiError(429, "rate_limited", refusal.message, retryable=True, retry_after=refusal.retry_after)


def _public_status(demo: PublicDemo, now: datetime) -> dict:
    return {
        "launch_enabled": demo.launch_enabled,
        "launches_left": demo.ledger.launches_left(now, demo.caps),
        "delete_after_minutes": int(demo.delete_after.total_seconds() // 60),
        "shutdown_after_minutes": int(demo.shutdown_after.total_seconds() // 60),
    }


def _check_public_launch(demo: PublicDemo, access_code: str | None, visitor: str) -> None:
    """The kill switch, then the tries-per-visitor limit, then the access code.
    Raises ApiError when the launch may not go ahead."""
    if not demo.launch_enabled:
        raise ApiError(503, "launches_disabled", "Creating runtimes is switched off for this demo right now.")
    # Every try counts, right or wrong, and the limit is checked BEFORE the code:
    # otherwise someone could keep guessing until a guess got through.
    _refuse_if_limited(demo.code_attempts.refusal(visitor))
    if not secret_matches(access_code, demo.access_code):
        raise ApiError(401, "access_code_invalid", "That access code is not right.")


def _reserve_public_launch(demo: PublicDemo, now: datetime) -> None:
    """Counts this launch against the caps, or raises 429 when they are used up.

    Counted before the launch starts, and kept even if it fails: a failed launch
    may still have created an agent. See ledger.py.
    """
    if demo.ledger.try_reserve(now, demo.caps):
        return
    next_midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    if demo.ledger.launches_left(next_midnight, demo.caps) > 0:
        # Only today's cap is used up: say when it starts again.
        raise ApiError(
            429,
            "launch_cap_reached",
            "This demo has created as many runtimes as it may today. Please try again tomorrow.",
            retryable=True,
            retry_after=int((next_midnight - now).total_seconds()) + 1,
        )
    raise ApiError(429, "launch_cap_reached", "This demo has created all the runtimes it may.")


def _ledger_writer(demo: PublicDemo) -> Callable[[str, datetime], datetime]:
    """Writes each new agent into the ledger, so the clean-up job deletes it, and
    says when that will be."""

    def record(agent_id: str, created_at: datetime) -> datetime:
        demo.ledger.record_agent(agent_id, created_at)
        return created_at + demo.delete_after

    return record


def _describe(error: Exception) -> str:
    """A short description of a Runta failure with no raw server text in it."""
    if isinstance(error, RuntaApiError):
        return error.safe_summary()
    if isinstance(error, httpx.TimeoutException):
        return "Runta did not answer in time"
    return "Runta could not be reached"
