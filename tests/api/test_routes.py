"""End-to-end in mock mode: the real FastAPI app with the mock Runta and mock
extractor, walked through the same steps as the page.

FastAPI's TestClient calls the app in memory. No Runta or Anthropic call is
possible here because the live clients are never created.
"""

import threading

import pytest
from fastapi.testclient import TestClient

from backend.api.routes import PUBLIC_DIR, AppConfig, create_app
from backend.mock import MockRunta, mock_extract
from backend.runta import flow
from backend.runta.client import RuntaApiError

FAST = flow.Timing(poll_interval_seconds=0.001, timeout_seconds=2, savings_attempts=1)
S_FIELDS = {"task_size": "S", "usage": "test", "budget_usd": None, "runs_per_day": 1}


def make_client(create_runta=MockRunta, extract=mock_extract) -> TestClient:
    config = AppConfig(
        mock_mode=True,
        create_runta=create_runta,
        extract=extract,
        timing=FAST,
        dashboard_url="https://dashboard.example.test",
    )
    # The base_url sets the Host header to what a browser on this machine would send.
    return TestClient(create_app(config), base_url="http://127.0.0.1:5178")


@pytest.fixture
def client() -> TestClient:
    return make_client()


def test_status_then_chat_then_launch(client):
    status = client.get("/api/status").json()
    assert status["mock_mode"] is True and status["provider_ready"] is True
    assert "before anything runs" in status["greeting"]  # Tailor introduces itself first

    response = client.post("/api/chat", json={"message": "Try a small scraping script 3 times a day. Budget $40 a month."})
    assert response.status_code == 200
    plan = response.json()["plan"]  # nothing is missing, so no follow-up question
    assert plan["fields"] == {"task_size": "M", "usage": "test", "budget_usd": 40, "runs_per_day": 3, "runs_per_day_is_default": False, "task_kind": "scraping", "needs_state": False, "needs_state_is_assumed": False, "needs_credentials": False, "target_domains": [], "quick_suspend": False}
    assert plan["memory_mib"] == 2048

    response = client.post("/api/launch", json={"fields": plan["fields"]})
    assert response.status_code == 200
    result = response.json()["result"]
    # The policy Runta "echoed back" is the one from the plan: really applied.
    assert result["applied_idle_policy"] == plan["idle_policy"]
    assert result["applied_auto_shutdown_policy"] == plan["auto_shutdown_policy"]
    # 5,005 of 33,864 tokens, the event recorded on 2026-12-05.
    assert result["savings"]["saved_tokens"] == 5005
    assert result["savings"]["percent"] == pytest.approx(14.78, abs=0.01)


def test_chat_returns_tailors_first_suggestion_next_to_the_plan(client):
    reply = client.post("/api/chat", json={"message": "Summarize my inbox 3 times a day. Budget $20."}).json()
    # 3 runs a day: more than 2, so the plan suspends instead of shutting down (spec defaults).
    assert reply["plan"]["fields"]["usage"] == "always_on"
    assert reply["suggestion"]["change"]["title"] == "Suspend after 4 idle minutes"


def test_plan_endpoint_brings_the_next_suggestion_and_creates_nothing(client):
    fields = {**S_FIELDS, "usage": "always_on", "runs_per_day": 3, "task_kind": "reading"}
    first = client.post("/api/plan", json={"fields": fields}).json()["suggestion"]
    assert first["change"]["topic"] == "suspend"

    # Accept: send its fields and say the topic is answered. The next one comes.
    second = client.post("/api/plan", json={"fields": first["plan"]["fields"], "answered": ["suspend"]}).json()
    assert second["suggestion"]["change"]["topic"] == "runs"

    # Keep mine: same fields, topic answered. It does not come back.
    kept = client.post("/api/plan", json={"fields": fields, "answered": ["suspend", "runs"]}).json()
    assert kept["suggestion"] is None

    # The launch rebuilds the same plan from the fields alone.
    launched = client.post("/api/launch", json={"fields": first["plan"]["fields"]}).json()
    assert launched["plan"] == first["plan"]


def say(client, message: str, state: dict | None = None) -> dict:
    """One chat turn, sending back the state from the last reply, as the page does."""
    response = client.post("/api/chat", json={"message": message, "state": state or {}})
    assert response.status_code == 200, response.json()
    return response.json()


def test_chat_keeps_what_it_was_told_and_asks_for_what_is_missing(client):
    # Frequency before the task: it is kept, and not asked for again.
    first = say(client, "3 time a day")
    assert first["question"]["slot"] == "task"
    assert first["question"]["text"].startswith("Got it: 3 times a day.")

    second = say(client, "Summarize my inbox", first["state"])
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


def test_rejects_bad_input(client):
    assert client.post("/api/chat", json={"message": "   "}).status_code == 400
    assert client.post("/api/chat", json={"message": "x" * 2001}).status_code == 400
    assert client.post("/api/chat", json={}).status_code == 400
    assert client.post("/api/chat", json={"message": "x", "state": {"runs_per_day": -1}}).status_code == 400
    assert client.post("/api/chat", json={"message": "x", "state": {"admin": True}}).status_code == 400
    assert client.post("/api/launch", json={"fields": {"task_size": "XL"}}).status_code == 400
    assert client.post("/api/plan", json={"fields": {**S_FIELDS, "runs_per_day": 0}}).status_code == 400
    assert client.post("/api/plan", json={"fields": {**S_FIELDS, "task_kind": "hacking"}}).status_code == 400
    assert client.post("/api/plan", json={"fields": {**S_FIELDS, "vcpus": 64}}).status_code == 400  # unknown key
    assert client.post("/api/plan", json={"fields": S_FIELDS, "answered": ["anything"]}).status_code == 400
    assert client.post("/api/plan", json={"fields": S_FIELDS, "answered": ["runs"] * 4}).status_code == 400
    assert client.post("/api/chat", content="x" * 20_000, headers={"Content-Type": "application/json"}).status_code == 413


def test_rejects_requests_from_another_website(client):
    # Browsers mark requests started by another site, including simple GETs.
    assert client.get("/api/status", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    # A cross-site POST carries the other site's Origin.
    assert client.post("/api/launch", json={"fields": S_FIELDS}, headers={"Origin": "https://evil.example"}).status_code == 403
    # A plain HTML form cannot send JSON.
    assert client.post("/api/launch", content="{}", headers={"Content-Type": "text/plain"}).status_code == 403
    # Another domain name pointed at 127.0.0.1 (DNS rebinding) shows up in Host.
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 403


def test_refuses_a_second_launch_while_one_is_running():
    first_is_running = threading.Event()
    let_first_finish = threading.Event()

    class SlowRunta(MockRunta):
        def create_agent(self, name, model_provider_id):
            first_is_running.set()
            let_first_finish.wait(timeout=5)
            return super().create_agent(name, model_provider_id)

    client = make_client(SlowRunta)
    statuses = []
    first = threading.Thread(target=lambda: statuses.append(client.post("/api/launch", json={"fields": S_FIELDS}).status_code))
    first.start()
    first_is_running.wait(timeout=5)

    assert client.post("/api/launch", json={"fields": S_FIELDS}).status_code == 409

    let_first_finish.set()
    first.join()
    assert statuses == [200]
    # Once the first one is done, launching is possible again.
    assert client.post("/api/launch", json={"fields": S_FIELDS}).status_code == 200


def test_missing_provider_is_reported_up_front_and_launch_is_refused():
    client = make_client(lambda: MockRunta(has_provider=False))
    status = client.get("/api/status").json()
    assert status["provider_ready"] is False
    assert status["dashboard_url"] == "https://dashboard.example.test"
    assert client.post("/api/launch", json={"fields": S_FIELDS}).status_code == 409


def test_a_failed_launch_tells_the_user_what_happened_to_the_agent():
    class RunFails(MockRunta):
        def get_run(self, agent_id, run_id):
            return {"id": run_id, "status": "failed"}

    response = make_client(RunFails).post("/api/launch", json={"fields": S_FIELDS})
    assert response.status_code == 502
    assert "accepted our request to delete the agent" in response.json()["error"]


@pytest.mark.parametrize("message", ["Summarize my inbox 5000 times a day", "Summarize my inbox. Budget $9999999"])
def test_out_of_range_numbers_get_a_clear_message_not_a_server_error(client, message):
    response = client.post("/api/chat", json={"message": message})
    assert response.status_code == 422
    assert "out of range" in response.json()["error"]


def test_an_unexpected_error_is_logged_by_type_only(caplog):
    def broken_extract(message, pending):
        raise RuntimeError(f"something broke while handling: {message}")

    client = make_client(extract=broken_extract)
    response = client.post("/api/chat", json={"message": "my private task text"})

    assert response.status_code == 500
    assert response.json() == {"error": "Something went wrong on the server."}
    # Neither the response nor the log repeats what the user typed.
    assert "RuntimeError" in caplog.text
    assert "my private task text" not in caplog.text


def test_unconfirmed_create_tells_the_user_to_check_the_dashboard():
    class Create504(MockRunta):
        def create_agent(self, name, model_provider_id):
            raise RuntaApiError(504, None)

    response = make_client(Create504).post("/api/launch", json={"fields": S_FIELDS})
    assert response.status_code == 502
    assert "check the Runta dashboard" in response.json()["error"]
    assert "No agent was created" not in response.json()["error"]


def test_the_big_repo_starter_example_runs_once_a_night(client):
    first = say(client, "Run our repo's tests every night")
    assert first["question"]["slot"] == "budget_usd"

    fields = say(client, "about 150", first["state"])["plan"]["fields"]
    assert (fields["task_size"], fields["runs_per_day"], fields["runs_per_day_is_default"]) == ("L", 1, False)
