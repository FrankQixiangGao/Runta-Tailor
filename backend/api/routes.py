"""The FastAPI app: serves the built page and three small JSON endpoints
(/api/status, /api/chat, /api/launch).

Security notes (the server can create billable resources, so these matter):
- It listens on 127.0.0.1 only (see server.py), so nothing else on the network can reach it.
- API keys stay in this process. No response ever contains one.
- Every request must be addressed to localhost, and API calls must come from our
  own page (see security.py). That stops another website open in the browser
  from calling it.
- Request bodies are size-limited and every field is validated before use.
- Only one launch runs at a time, so a double click cannot create two agents.
- Raw error text from Runta or Anthropic is never logged or sent to the browser:
  only the HTTP status and error code are kept.
- An unexpected error is logged by its type name only (no traceback, no message),
  because both can contain what the user typed.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from backend.api import security
from backend.planning import pricing
from backend.planning.extract import FOLLOW_UP_QUESTIONS, GREETING, ExtractionError, ModelUnavailableError, NoTaskError
from backend.planning.sizing import TaskFields, build_plan, parse_task_fields
from backend.runta import flow
from backend.runta.client import RuntaApiError

log = logging.getLogger("backend")

MAX_DESCRIPTION_CHARS = 2000
MAX_ANSWER_CHARS = 200

# The page is built by `npm run build` in frontend/ into this folder.
PUBLIC_DIR = Path(__file__).parent.parent.parent / "public"
# The only files the server will ever send. A fixed list means no path tricks.
STATIC_FILES = {
    "/": ("index.html", "text/html"),
    "/assets/app.js": ("assets/app.js", "text/javascript"),
    "/assets/app.css": ("assets/app.css", "text/css"),
}


@dataclass(frozen=True)
class AppConfig:
    mock_mode: bool
    # Makes a Runta client. A function, so mock mode gets a fresh fake for each launch.
    create_runta: Callable[[], flow.RuntaApi]
    # Turns (description, follow-up answers) into TaskFields: the Claude extractor or the mock one.
    extract: Callable[[str, dict[str, str]], TaskFields]
    timing: flow.Timing
    # Where to send the user to add a model provider.
    dashboard_url: str


class ApiError(Exception):
    """An error whose message is safe to show in the browser, with its HTTP status."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class ChatRequest(BaseModel):
    description: str
    # The user's replies to follow-up questions so far, by field name.
    answers: dict[str, str] = {}


class LaunchRequest(BaseModel):
    fields: dict


def create_app(config: AppConfig) -> FastAPI:
    # No /docs or /openapi.json pages: the fixed routes below are all there is.
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    # Held while a launch is running. One per app, so each server has its own.
    launch_lock = threading.Lock()

    # ----- Checks that run before every request -----

    @app.middleware("http")
    async def reject_unsafe_requests(request: Request, call_next):
        if not security.is_addressed_to_localhost(request):
            return _error_response(403, "Forbidden")
        if request.url.path.startswith("/api/") and not security.is_from_our_page(request):
            return _error_response(403, "Forbidden")
        if request.method == "POST" and not security.has_small_body(request):
            return _error_response(413, "Request too large.")
        try:
            return await call_next(request)
        except Exception as error:
            # A bug or something we did not plan for. Catching it here, rather than
            # letting it reach uvicorn, keeps the full traceback out of the log.
            log.error("Unexpected error: %s", type(error).__name__)
            return _error_response(500, "Something went wrong on the server.")

    # ----- How errors become responses -----

    @app.exception_handler(ApiError)
    async def on_api_error(request: Request, error: ApiError):
        return _error_response(error.status, error.message)

    @app.exception_handler(RequestValidationError)
    async def on_invalid_request(request: Request, error: RequestValidationError):
        # FastAPI's default answer repeats the bad input back. Keep it short instead.
        return _error_response(400, "Invalid request.")

    # ----- The page -----

    def send_static_file(request: Request):
        filename, media_type = STATIC_FILES[request.url.path]
        return FileResponse(PUBLIC_DIR / filename, media_type=media_type, headers={"Cache-Control": "no-store"})

    for url_path in STATIC_FILES:
        app.add_api_route(url_path, send_static_file, methods=["GET"])

    # ----- The API -----
    # These are plain `def` functions (not `async def`), so FastAPI runs each one in
    # a worker thread. The slow launch therefore does not block other requests.

    @app.get("/api/status")
    def status():
        """Step 1 of the page: is this mock mode, and is a model provider set up?"""
        try:
            providers = config.create_runta().list_model_providers()
        except (RuntaApiError, httpx.HTTPError) as error:
            raise ApiError(502, f"Could not check your Runta account: {_describe(error)}.")
        return {
            "mock_mode": config.mock_mode,
            "provider_ready": len(providers) > 0,
            "dashboard_url": config.dashboard_url,
            "prices_as_of": pricing.PRICES_AS_OF,
        }

    @app.post("/api/chat")
    def chat(body: ChatRequest) -> dict:
        """One chat turn: a greeting (no task yet), a follow-up question, or the finished plan.

        The server keeps no conversation state. The page sends the description and
        every answer so far each time. Creates nothing in Runta.
        """
        description = body.description.strip()
        if not description:
            raise ApiError(400, "Please describe your task.")
        if len(description) > MAX_DESCRIPTION_CHARS:
            raise ApiError(400, f"Please keep the description under {MAX_DESCRIPTION_CHARS} characters.")
        for field, answer in body.answers.items():
            if field not in FOLLOW_UP_QUESTIONS or len(answer) > MAX_ANSWER_CHARS:
                raise ApiError(400, "Invalid request.")

        try:
            fields = config.extract(description, body.answers)
        except NoTaskError:
            if body.answers:
                # We already have a task and asked a question: do not throw the task
                # away. The error keeps the question open on the page.
                raise ApiError(422, str(ExtractionError()))
            # "Hi" or small talk: say hello and ask for the task before anything else.
            return {"greeting": GREETING}
        except ExtractionError as error:
            raise ApiError(422, str(error))
        except ModelUnavailableError as error:
            log.error("Extraction failed: %s", error)
            raise ApiError(502, "Could not read your message right now. Please try again.")

        # Ask about one missing field at a time, frequency first and budget last, so the
        # chat does not open with a money question. Each question is asked only once:
        # if the answer still gives no value, the plan uses a labelled default
        # (no budget, or one run a day) instead of asking forever.
        still_missing = {
            "runs_per_day": fields.runs_per_day_is_default,
            "budget_usd": fields.budget_usd is None,
        }
        for field, is_missing in still_missing.items():
            if is_missing and field not in body.answers:
                text = f"{_acknowledge(fields, body.answers)} {FOLLOW_UP_QUESTIONS[field]}"
                return {"question": {"field": field, "text": text}}

        return {"plan": build_plan(fields)}

    @app.post("/api/launch")
    def launch(body: LaunchRequest) -> dict:
        """Creates the agent and does the first run.

        The browser sends back the four fields. We validate them again and rebuild
        the plan here, so the browser cannot choose sizes or policies directly.
        """
        try:
            fields = parse_task_fields(body.fields)
        except ValueError:
            raise ApiError(400, "Invalid plan. Please start again.")
        built_plan = build_plan(fields)

        # A second click, a second tab or a retry must not create a second agent.
        if not launch_lock.acquire(blocking=False):
            raise ApiError(409, "A setup is already running. Please wait for it to finish.")
        try:
            result = flow.launch(config.create_runta(), built_plan, config.timing)
        except flow.NoModelProviderError:
            raise ApiError(409, "No model provider is configured in Runta.")
        except flow.AgentMaybeCreatedError:
            log.error("Create-agent request was not confirmed; an agent may exist without policies.")
            raise ApiError(
                502,
                "Runta did not confirm that the agent was created (no answer, or a server error). "
                "An agent may exist anyway, WITHOUT auto-suspend. Please check the Runta dashboard "
                "and delete it if it is there.",
            )
        except flow.LaunchError as error:
            log.error("Launch failed after the agent was created: %s", error)
            if error.delete_accepted:
                what_happened_to_agent = (
                    "Runta accepted our request to delete the agent that was created, "
                    "so it should not keep costing money."
                )
            else:
                what_happened_to_agent = (
                    f"The agent that was created could NOT be deleted (id {error.agent_id}). "
                    "It may still cost money: please delete it in the Runta dashboard."
                )
            raise ApiError(502, f"Setup did not finish: {error} {what_happened_to_agent}")
        except (RuntaApiError, httpx.HTTPError) as error:
            # Listing providers failed, or Runta clearly refused the create request (a 4xx).
            raise ApiError(502, f"Setup could not start: {_describe(error)}. No agent was created.")
        finally:
            launch_lock.release()

        return {"plan": built_plan, "result": result}

    return app


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


SIZE_WORDS = {"S": "light", "M": "medium-sized", "L": "heavy"}


def _acknowledge(fields: TaskFields, answers: dict[str, str]) -> str:
    """A short line that repeats back what we understood, put before the next question.

    Built from the checked fields only, never from the user's raw text.
    """
    if "runs_per_day" in answers:
        # The user just answered the frequency question.
        if fields.runs_per_day_is_default:
            return "OK, I will assume once a day."
        if fields.runs_per_day == 1:
            return "OK, once a day."
        if fields.runs_per_day == int(fields.runs_per_day):
            return f"OK, {fields.runs_per_day:g} times a day."
        return "OK."  # e.g. once a week = 0.14 a day: do not print an odd number
    return f"Got it, that sounds like a {SIZE_WORDS[fields.task_size]} task."


def _error_response(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _describe(error: Exception) -> str:
    """A short description of a Runta failure with no raw server text in it."""
    if isinstance(error, RuntaApiError):
        return error.safe_summary()
    if isinstance(error, httpx.TimeoutException):
        return "Runta did not answer in time"
    return "Runta could not be reached"
