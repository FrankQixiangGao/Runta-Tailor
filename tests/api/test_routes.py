"""End-to-end in mock mode: the real FastAPI app with the mock Runta and mock
extractor, walked through the same steps as the page.

FastAPI's TestClient calls the app in memory. No Runta or Anthropic call is
possible here because the live clients are never created.
"""

import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.api.routes import PUBLIC_DIR, AppConfig, create_app
from backend.mock import MockRunta, mock_extract
from backend.runta import flow
from backend.runta.client import RuntaApiError
from backend.runta.launch_store import Launch, MemoryLaunchStore

FAST = flow.Timing(poll_interval_seconds=0.001, timeout_seconds=2, savings_attempts=1)
S_FIELDS = {"task_size": "S", "usage": "test", "budget_usd": None, "runs_per_day": 1}


def run_now(job):
    """Runs a launch's background job on the spot, so a test sees how it ended at once."""
    job()


def make_client(create_runta=MockRunta, extract=mock_extract, run_in_background=run_now, **config_changes) -> TestClient:
    config = AppConfig(
        mock_mode=True,
        create_runta=create_runta,
        extract=extract,
        timing=FAST,
        dashboard_url="https://dashboard.example.test",
        run_in_background=run_in_background,
        # No GitHub calls in tests: a well-formed link is taken as it is, unless a test says otherwise.
        check_repo=config_changes.pop("check_repo", lambda repo: repo),
        **config_changes,
    )
    # The base_url sets the Host header to what a browser on this machine would send.
    return TestClient(create_app(config), base_url="http://127.0.0.1:5178")


@pytest.fixture
def client() -> TestClient:
    return make_client()


def start_launch(client, fields=S_FIELDS, key=None, repo_url=None):
    """POST /v1/launches with a fresh Idempotency-Key (or the one given), as the page does."""
    body = {"fields": fields} if repo_url is None else {"fields": fields, "repo_url": repo_url}
    return client.post("/v1/launches", json=body, headers={"Idempotency-Key": key or str(uuid.uuid4())})


def launch(client, fields=S_FIELDS) -> dict:
    """Starts a launch and reads it back once it has ended (the background job runs at once here)."""
    started = start_launch(client, fields)
    assert started.status_code == 202, started.json()
    return client.get(f"/v1/launches/{started.json()['id']}").json()


def test_status_then_chat_then_launch(client):
    status = client.get("/v1/status").json()
    assert status["mock_mode"] is True and status["provider_ready"] is True
    assert "before anything runs" in status["greeting"]  # Tailor introduces itself first

    response = client.post("/v1/chat", json={"message": "Try a small scraping script 3 times a day. Budget $40 a month."})
    assert response.status_code == 200
    plan = response.json()["plan"]  # nothing is missing, so no follow-up question
    assert plan["fields"] == {"task_size": "M", "usage": "test", "budget_usd": 40, "runs_per_day": 3, "runs_per_day_is_default": False, "task_kind": "scraping", "needs_credentials": False, "target_domains": [], "quick_suspend": False, "runs_per_day_confirmed": False, "runs_per_day_lowered_from": None}
    assert plan["memory_mib"] == 2048

    launched = launch(client, plan["fields"])
    assert launched["status"] == "succeeded" and launched["step"] is None
    assert launched["plan"] == plan
    result = launched["result"]
    # The policy Runta "echoed back" is the one from the plan: really applied.
    assert result["applied_idle_policy"] == plan["idle_policy"]
    assert result["applied_auto_shutdown_policy"] == plan["auto_shutdown_policy"]
    # 5,005 of 33,864 tokens, the event recorded on 2026-12-05.
    assert result["savings"]["saved_tokens"] == 5005
    assert result["savings"]["percent"] == pytest.approx(14.78, abs=0.01)


def test_chat_returns_tailors_first_suggestion_next_to_the_plan(client):
    first = say(client, "Summarize my inbox 3 times a day. Budget $20.")
    assert first["question"]["slot"] == "runs_per_day"  # the push back on frequency comes first
    reply = say(client, "keep 3", first["state"])
    # 3 runs a day: more than 2, so the plan suspends instead of shutting down (spec defaults).
    assert reply["plan"]["fields"]["usage"] == "always_on"
    assert reply["suggestion"]["change"]["title"] == "Suspend after 4 idle minutes"


def test_plan_endpoint_brings_the_next_suggestion_and_creates_nothing(client):
    fields = {**S_FIELDS, "usage": "always_on", "runs_per_day": 3, "task_kind": "reading"}
    first = client.post("/v1/plans", json={"fields": fields}).json()["suggestion"]
    assert first["change"]["topic"] == "suspend"

    # Accept: send its fields and say the topic is answered. The next one comes.
    second = client.post("/v1/plans", json={"fields": first["plan"]["fields"], "answered": ["suspend"]}).json()
    assert second["suggestion"]["change"]["topic"] == "runs"

    # Keep mine: same fields, topic answered. It does not come back.
    kept = client.post("/v1/plans", json={"fields": fields, "answered": ["suspend", "runs"]}).json()
    assert kept["suggestion"] is None

    # The launch rebuilds the same plan from the fields alone.
    assert launch(client, first["plan"]["fields"])["plan"] == first["plan"]


def say(client, message: str, state: dict | None = None) -> dict:
    """One chat turn, sending back the state from the last reply, as the page does."""
    response = client.post("/v1/chat", json={"message": message, "state": state or {}})
    assert response.status_code == 200, response.json()
    return response.json()


def test_chat_keeps_what_it_was_told_and_asks_for_what_is_missing(client):
    # Frequency before the task: it is kept, and not asked for again.
    first = say(client, "3 time a day")
    assert first["question"]["slot"] == "task"
    assert first["question"]["text"].startswith("Got it: 3 times a day.")

    second = say(client, "Summarize my inbox", first["state"])
    assert second["question"]["slot"] == "runs_per_day"  # 3 a day for a reading task: pushed back on
    second = say(client, "keep it", second["state"])
    assert second["question"]["slot"] == "budget_usd"

    third = say(client, "about 30", second["state"])
    assert third["text"].startswith("Got it: a $30 monthly budget.")
    assert (third["plan"]["fields"]["runs_per_day"], third["plan"]["fields"]["budget_usd"]) == (3, 30)
    # A plan ends the conversation: the next message starts from an empty state.
    assert third["state"]["task"] is None and third["state"]["asked"] == {}


@pytest.mark.parametrize("message", ["Hi", "hello!", "What can you do?", "你好"])
def test_small_talk_gets_asked_for_the_task(client, message):
    reply = say(client, message)
    assert reply["question"]["slot"] == "task"
    assert reply["question"]["text"].startswith("What should the agent actually do?")


def test_unsure_answers_end_in_a_labelled_default_not_a_loop(client):
    reply = say(client, "Summarize my inbox")
    reply = say(client, "not sure", reply["state"])
    reply = say(client, "not sure", reply["state"])
    # The frequency was asked twice: it moves on to the budget and says what it assumed.
    assert reply["question"]["slot"] == "budget_usd"
    assert reply["question"]["text"].startswith("I will assume it runs once a day")

    reply = say(client, "no budget", reply["state"])
    assert reply["plan"]["fields"]["runs_per_day"] == 1
    assert reply["plan"]["fields"]["runs_per_day_is_default"] is True


@pytest.mark.skipif(not (PUBLIC_DIR / "index.html").exists(), reason="page not built: run `npm run build` in frontend/")
def test_serves_the_built_page_and_no_other_files(client):
    assert client.get("/").status_code == 200
    assert client.get("/assets/app.js").status_code == 200
    assert client.get("/assets/app.css").status_code == 200
    assert client.get("/assets/../../.env").status_code == 404
    assert client.get("/.env").status_code == 404
    assert client.get("/docs").status_code == 404


def test_the_api_describes_itself_at_v1_docs(client):
    assert client.get("/v1/docs").status_code == 200
    paths = client.get("/v1/openapi.json").json()["paths"]
    assert {"/v1/status", "/v1/chat", "/v1/plans", "/v1/launches", "/v1/launches/{launch_id}"} <= set(paths)
    # The fingerprint stays on the server; the clean-up route is not for the public.
    assert "fingerprint" not in client.get("/v1/openapi.json").json()["components"]["schemas"]["Launch"]["properties"]
    assert "/v1/cleanup" not in paths


def test_rejects_bad_input(client):
    assert client.post("/v1/chat", json={"message": "   "}).status_code == 400
    assert client.post("/v1/chat", json={"message": "x" * 2001}).status_code == 400
    assert client.post("/v1/chat", json={}).status_code == 400
    assert client.post("/v1/chat", json={"message": "x", "state": {"runs_per_day": -1}}).status_code == 400
    assert client.post("/v1/chat", json={"message": "x", "state": {"admin": True}}).status_code == 400
    assert start_launch(client, {"task_size": "XL"}).status_code == 400
    assert client.post("/v1/plans", json={"fields": {**S_FIELDS, "runs_per_day": 0}}).status_code == 400
    assert client.post("/v1/plans", json={"fields": {**S_FIELDS, "task_kind": "hacking"}}).status_code == 400
    assert client.post("/v1/plans", json={"fields": {**S_FIELDS, "vcpus": 64}}).status_code == 400  # unknown key
    assert client.post("/v1/plans", json={"fields": S_FIELDS, "answered": ["anything"]}).status_code == 400
    assert client.post("/v1/plans", json={"fields": S_FIELDS, "answered": ["runs"] * 4}).status_code == 400
    assert client.post("/v1/chat", content="x" * 20_000, headers={"Content-Type": "application/json"}).status_code == 413


def test_rejects_requests_from_another_website(client):
    # Browsers mark requests started by another site, including simple GETs.
    assert client.get("/v1/status", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    # A cross-site POST carries the other site's Origin.
    assert client.post("/v1/launches", json={"fields": S_FIELDS}, headers={"Origin": "https://evil.example"}).status_code == 403
    # A plain HTML form cannot send JSON.
    assert client.post("/v1/launches", content="{}", headers={"Content-Type": "text/plain"}).status_code == 403
    # Another domain name pointed at 127.0.0.1 (DNS rebinding) shows up in Host.
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 403


def test_errors_have_one_shape_with_a_code(client):
    response = client.post("/v1/chat", json={"message": "   "})
    assert response.status_code == 400
    assert response.json() == {"error": {"code": "message_empty", "message": "Please write a message.", "retryable": False}}


def test_the_same_idempotency_key_never_creates_a_second_agent():
    created = []

    class CountingRunta(MockRunta):
        def create_agent(self, name, model_provider_id):
            created.append(name)
            return super().create_agent(name, model_provider_id)

    client = make_client(CountingRunta)
    first = start_launch(client, key="same-key-123")
    again = start_launch(client, key="same-key-123")  # a retry, or a double click

    assert first.status_code == again.status_code == 202
    assert first.json()["id"] == again.json()["id"]
    assert len(created) == 1
    # The same key with a different plan is a mistake, not a retry.
    other = start_launch(client, {**S_FIELDS, "task_size": "L"}, key="same-key-123")
    assert other.status_code == 422
    assert other.json()["error"]["code"] == "idempotency_key_reused"


def test_a_launch_needs_an_idempotency_key(client):
    response = client.post("/v1/launches", json={"fields": S_FIELDS})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "idempotency_key_missing"


def test_a_running_launch_shows_its_step_and_ends_on_its_own():
    in_first_run = threading.Event()
    let_it_finish = threading.Event()

    class SlowRun(MockRunta):
        def get_run(self, agent_id, run_id):
            in_first_run.set()
            let_it_finish.wait(timeout=5)
            return super().get_run(agent_id, run_id)

    # A real background thread, as on the server: the POST answers before the launch ends.
    client = make_client(SlowRun, run_in_background=lambda job: threading.Thread(target=job, daemon=True).start())
    started = start_launch(client)
    assert started.status_code == 202
    launch_id = started.json()["id"]

    assert in_first_run.wait(timeout=5)
    running = client.get(f"/v1/launches/{launch_id}").json()
    assert (running["status"], running["step"]) == ("running", "first_run")
    assert running["agent_id"] is not None and running["result"] is None

    let_it_finish.set()
    for _ in range(200):
        ended = client.get(f"/v1/launches/{launch_id}").json()
        if ended["status"] != "running":
            break
        threading.Event().wait(0.01)
    assert ended["status"] == "succeeded"
    assert ended["result"]["savings"]["saved_tokens"] == 5005


def test_a_launch_whose_server_stopped_is_reported_as_interrupted():
    store = MemoryLaunchStore()
    now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    plan = launch(make_client())["plan"]
    store.save(
        Launch.model_validate(
            {"id": "a" * 32, "status": "running", "step": "first_run", "plan": plan,
             "created_at": now, "updated_at": now, "fingerprint": "x"}
        )
    )
    client = make_client(launch_store=store, now=lambda: now + timedelta(minutes=9))

    interrupted = client.get(f"/v1/launches/{'a' * 32}").json()
    assert interrupted["status"] == "failed"
    assert interrupted["error"]["code"] == "launch_interrupted"


def test_an_unknown_launch_is_404(client):
    assert client.get("/v1/launches/nope").json()["error"]["code"] == "not_found"


def test_missing_provider_is_reported_up_front_and_launch_is_refused():
    client = make_client(lambda: MockRunta(has_provider=False))
    status = client.get("/v1/status").json()
    assert status["provider_ready"] is False
    assert status["dashboard_url"] == "https://dashboard.example.test"
    failed = launch(client)
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "no_model_provider"


def test_a_failed_launch_tells_the_user_what_happened_to_the_agent():
    class RunFails(MockRunta):
        def get_run(self, agent_id, run_id):
            return {"id": run_id, "status": "failed"}

    failed = launch(make_client(RunFails))
    assert failed["status"] == "failed"
    assert "accepted our request to delete the runtime" in failed["error"]["message"]


@pytest.mark.parametrize("message", ["Summarize my inbox 5000 times a day", "Summarize my inbox. Budget $9999999"])
def test_out_of_range_numbers_get_a_clear_message_not_a_server_error(client, message):
    response = client.post("/v1/chat", json={"message": message})
    assert response.status_code == 422
    assert "out of range" in response.json()["error"]["message"]


def test_an_unexpected_error_is_logged_by_type_only(caplog):
    def broken_extract(message, pending):
        raise RuntimeError(f"something broke while handling: {message}")

    client = make_client(extract=broken_extract)
    response = client.post("/v1/chat", json={"message": "my private task text"})

    assert response.status_code == 500
    assert response.json()["error"] == {
        "code": "internal_error",
        "message": "Something went wrong on the server.",
        "retryable": False,
    }
    # Neither the response nor the log repeats what the user typed.
    assert "RuntimeError" in caplog.text
    assert "my private task text" not in caplog.text


def test_unconfirmed_create_tells_the_user_to_check_the_dashboard():
    class Create504(MockRunta):
        def create_agent(self, name, model_provider_id):
            raise RuntaApiError(504, None)

    failed = launch(make_client(Create504))
    assert failed["error"]["code"] == "runta_unavailable"
    assert "check the Runta dashboard" in failed["error"]["message"]
    assert "No runtime was created" not in failed["error"]["message"]


def test_the_big_repo_starter_example_runs_once_a_night(client):
    first = say(client, "Run our repo's tests every night")
    assert first["question"]["slot"] == "budget_usd"

    fields = say(client, "about 150", first["state"])["plan"]["fields"]
    assert (fields["task_size"], fields["runs_per_day"], fields["runs_per_day_is_default"]) == ("L", 1, False)


def test_cleanup_exists_only_on_the_public_demo(client):
    # The clean-up job deletes demo agents on Cloud Run; a local server has no such route.
    assert client.post("/v1/cleanup", json={}).status_code == 404


def test_fastapis_own_errors_have_the_same_shape(client):
    assert client.get("/v1/nope").json()["error"]["code"] == "route_not_found"
    assert client.delete("/v1/status").json()["error"]["code"] == "method_not_allowed"


def test_the_docs_describe_the_real_errors_and_the_required_key(client):
    launches = client.get("/v1/openapi.json").json()["paths"]["/v1/launches"]["post"]
    assert "422" not in launches["responses"]  # validation errors are 400 here
    assert launches["responses"]["default"]["content"]["application/json"]["schema"]["$ref"].endswith("ErrorResponse")
    key = next(p for p in launches["parameters"] if p["name"] == "idempotency-key")
    assert key["required"] is True


def test_a_stopping_server_records_its_running_launches_as_interrupted(monkeypatch):
    monkeypatch.setattr("backend.api.routes.SHUTDOWN_GRACE_SECONDS", 0.1)
    in_first_run = threading.Event()

    class NeverEnds(MockRunta):
        def get_run(self, agent_id, run_id):
            in_first_run.set()
            threading.Event().wait(5)
            return super().get_run(agent_id, run_id)

    store = MemoryLaunchStore()
    app_client = make_client(
        NeverEnds, run_in_background=lambda job: threading.Thread(target=job, daemon=True).start(), launch_store=store
    )
    with app_client:  # entering and leaving runs the server's start-up and shut-down
        launch_id = start_launch(app_client).json()["id"]
        assert in_first_run.wait(timeout=5)
    stopped = store.get(launch_id)
    assert stopped.status == "failed" and stopped.error["code"] == "launch_interrupted"
    assert stopped.agent_id is not None  # the page can still say which agent it was



# ----- A visitor's own repo -----


def test_a_launch_on_a_visitors_repo_runs_the_repo_task():
    prompts = []

    patches = []

    class RecordingRunta(MockRunta):
        def list_model_providers(self):
            return [{**provider, "base_url": "https://api.anthropic.com"} for provider in super().list_model_providers()]

        def create_run(self, agent_id, prompt):
            prompts.append(prompt)
            return super().create_run(agent_id, prompt)

        def patch_runtime_policy(self, runtime_id, expected_revision, patch):
            patches.append(patch)
            return super().patch_runtime_policy(runtime_id, expected_revision, patch)

    client = make_client(RecordingRunta)
    started = start_launch(client, repo_url="https://github.com/octocat/Hello-World")
    launched = client.get(f"/v1/launches/{started.json()['id']}").json()
    assert launched["status"] == "succeeded"
    assert launched["repo"] == "octocat/Hello-World"
    assert "https://github.com/octocat/Hello-World.git" in prompts[0]
    assert launched["result"]["answer"].startswith("(Mock mode")  # the mock says it read nothing

    # The network is locked to GitHub and the model provider's host.
    assert patches[0]["egress_policy"] == {
        "mode": "allowlist",
        "allowed_hosts": ["*.github.com", "*.githubusercontent.com", "api.anthropic.com", "github.com"],
    }

    # Without a link: the fixed sample task, as before, and the network left as it was.
    assert launch(client)["repo"] is None
    assert prompts[1] == flow.SAMPLE_RUN_PROMPT
    assert "egress_policy" not in patches[1]


def test_a_bad_repo_link_is_refused_before_anything_is_created():
    created = []

    class CountingRunta(MockRunta):
        def create_agent(self, name, model_provider_id):
            created.append(name)
            return super().create_agent(name, model_provider_id)

    def private_repo(repo):
        from backend.runta.repos import RepoProblem

        raise RepoProblem("repo_not_found", "No public GitHub repo at that link.")

    client = make_client(CountingRunta, check_repo=private_repo)
    bad = start_launch(client, repo_url="https://github.com/octocat/Hello-World/tree/main")
    assert (bad.status_code, bad.json()["error"]["code"]) == (400, "repo_url_invalid")
    hidden = start_launch(client, repo_url="https://github.com/someone/secret")
    assert (hidden.status_code, hidden.json()["error"]["code"]) == (404, "repo_not_found")
    assert created == []


def test_the_same_key_with_another_repo_is_a_mistake_not_a_retry(client):
    start_launch(client, key="key-with-repo", repo_url="https://github.com/octocat/Hello-World")
    other = start_launch(client, key="key-with-repo", repo_url="https://github.com/octocat/Spoon-Knife")
    assert other.json()["error"]["code"] == "idempotency_key_reused"


def test_a_retry_gets_its_launch_back_without_asking_github_again():
    asked = []

    def github(repo):
        asked.append(repo.full_name)
        if len(asked) > 1:
            from backend.runta.repos import RepoProblem

            raise RepoProblem("github_rate_limited", "GitHub is limiting checks.")
        return repo

    client = make_client(check_repo=github)
    first = start_launch(client, key="retry-with-repo", repo_url="https://github.com/octocat/Hello-World")
    # The same click again, typed a little differently: same repo, same launch, no new check.
    again = start_launch(client, key="retry-with-repo", repo_url="https://github.com/OctoCat/hello-world.git/")
    assert again.status_code == 202 and again.json()["id"] == first.json()["id"]
    assert asked == ["octocat/Hello-World"]
