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
from backend.planning.extract import NoTaskError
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

    response = client.post("/api/chat", json={"description": "Try a small scraping script 3 times a day. Budget $40 a month."})
    assert response.status_code == 200
    plan = response.json()["plan"]  # nothing is missing, so no follow-up question
    assert plan["fields"] == {"task_size": "M", "usage": "test", "budget_usd": 40, "runs_per_day": 3, "runs_per_day_is_default": False}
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


def test_chat_asks_for_missing_fields_one_at_a_time(client):
    description = "Summarize my inbox"

    # Frequency first, budget last, and each question repeats back what was understood.
    first = client.post("/api/chat", json={"description": description}).json()
    assert first["question"]["field"] == "runs_per_day"
    assert first["question"]["text"].startswith("Got it, that sounds like a light task.")

    second = client.post("/api/chat", json={"description": description, "answers": {"runs_per_day": "twice, so 2"}}).json()
    assert second["question"]["field"] == "budget_usd"
    assert second["question"]["text"].startswith("OK, 2 times a day.")

    answers = {"runs_per_day": "twice, so 2", "budget_usd": "about 30"}
    plan = client.post("/api/chat", json={"description": description, "answers": answers}).json()["plan"]
    assert plan["fields"]["budget_usd"] == 30
    assert plan["fields"]["runs_per_day"] == 2


@pytest.mark.parametrize("message", ["Hi", "hello!", "What can you do?", "你好"])
def test_a_greeting_gets_a_greeting_back_not_a_budget_question(client, message):
    reply = client.post("/api/chat", json={"description": message}).json()
    assert set(reply) == {"greeting"}
    assert "What should your agent do?" in reply["greeting"]


def test_no_task_while_a_question_is_open_is_an_error_not_a_greeting():
    # Live mode only: the model may call an odd answer "no task". The task must not be dropped.
    def says_no_task(description, answers):
        raise NoTaskError()

    response = make_client(extract=says_no_task).post(
        "/api/chat", json={"description": "Summarize my inbox", "answers": {"runs_per_day": "hmm?"}}
    )
    assert response.status_code == 422


def test_chat_never_asks_the_same_question_twice(client):
    # The user declines both questions: the plan falls back to labelled defaults.
    answers = {"budget_usd": "no budget", "runs_per_day": "not sure"}
    plan = client.post("/api/chat", json={"description": "Summarize my inbox", "answers": answers}).json()["plan"]
    assert plan["fields"]["budget_usd"] is None
    assert plan["fields"]["runs_per_day"] == 1
    assert plan["fields"]["runs_per_day_is_default"] is True


@pytest.mark.skipif(not (PUBLIC_DIR / "index.html").exists(), reason="page not built: run `npm run build` in frontend/")
def test_serves_the_built_page_and_no_other_files(client):
    assert client.get("/").status_code == 200
    assert client.get("/assets/app.js").status_code == 200
    assert client.get("/assets/app.css").status_code == 200
    assert client.get("/assets/../../.env").status_code == 404
    assert client.get("/.env").status_code == 404
    assert client.get("/docs").status_code == 404


def test_rejects_bad_input(client):
    assert client.post("/api/chat", json={"description": "   "}).status_code == 400
    assert client.post("/api/chat", json={"description": "x" * 2001}).status_code == 400
    assert client.post("/api/chat", json={}).status_code == 400
    assert client.post("/api/chat", json={"description": "x", "answers": {"task_size": "L"}}).status_code == 400
    assert client.post("/api/chat", json={"description": "x", "answers": {"budget_usd": "9" * 201}}).status_code == 400
    assert client.post("/api/launch", json={"fields": {"task_size": "XL"}}).status_code == 400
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


@pytest.mark.parametrize("description", ["Summarize my inbox 5000 times a day", "Summarize my inbox. Budget $9999999"])
def test_out_of_range_numbers_get_a_clear_message_not_a_server_error(client, description):
    response = client.post("/api/chat", json={"description": description})
    assert response.status_code == 422
    assert "out of range" in response.json()["error"]


def test_an_unexpected_error_is_logged_by_type_only(caplog):
    def broken_extract(description, answers):
        raise RuntimeError(f"something broke while handling: {description}")

    client = make_client(extract=broken_extract)
    response = client.post("/api/chat", json={"description": "my private task text"})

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
    description = "Clone our big company repo and run the tests every night."
    assert client.post("/api/chat", json={"description": description}).json()["question"]["field"] == "budget_usd"

    reply = client.post("/api/chat", json={"description": description, "answers": {"budget_usd": "about 150"}}).json()
    fields = reply["plan"]["fields"]
    assert (fields["task_size"], fields["runs_per_day"], fields["runs_per_day_is_default"]) == ("L", 1, False)
