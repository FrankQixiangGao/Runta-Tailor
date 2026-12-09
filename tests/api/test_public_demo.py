"""The public deploy's protections: access code, caps, kill switch, chat limit,
the Vercel-only origin check, and the 30-minute clean-up.

Runs the real app with the mock Runta and a MemoryLedger, so nothing leaves this
machine. The clock is a variable the tests move forward.
"""

from datetime import datetime, timedelta, timezone

import uuid

import pytest
from fastapi.testclient import TestClient

from backend.api.public_demo import PublicDemo, RateLimit, visitor_id
from backend.api.routes import AppConfig, create_app
from backend.mock import MockRunta, mock_extract
from backend.runta import flow
from backend.runta.client import RuntaApiError
from backend.runta.ledger import Caps, MemoryLedger

FAST = flow.Timing(poll_interval_seconds=0.001, timeout_seconds=2, savings_attempts=1)
S_FIELDS = {"task_size": "S", "usage": "test", "budget_usd": None, "runs_per_day": 1}
VERCEL = "https://tailor-demo.vercel.app"
CODE = "open-sesame"
TOKEN = "cleanup-secret"
START = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self) -> datetime:
        return self.now


class CountingRunta(MockRunta):
    """The mock Runta, remembering which agents it made and deleted. The app builds
    a new Runta for every request, so this record lives on the class; make_client
    clears it before each test."""

    deleted: list[str] = []
    next_id = 0

    def create_agent(self, name, model_provider_id):
        agent = super().create_agent(name, model_provider_id)
        CountingRunta.next_id += 1
        agent_id = f"agent-{CountingRunta.next_id}"
        return {**agent, "id": agent_id}

    def delete_agent(self, agent_id):
        CountingRunta.deleted.append(agent_id)


def make_demo(**changes) -> PublicDemo:
    values = dict(
        allowed_origin=VERCEL,
        access_code=CODE,
        cleanup_token=TOKEN,
        launch_enabled=True,
        caps=Caps(per_day=3, total=10),
        delete_after=timedelta(minutes=30),
        ledger=MemoryLedger(),
        chat_limit=RateLimit(per_minute=10, per_day=300),
        code_attempts=RateLimit(per_minute=5, per_day=50),
    )
    return PublicDemo(**{**values, **changes})


def make_client(demo: PublicDemo, clock: Clock, runta=CountingRunta) -> TestClient:
    CountingRunta.deleted = []
    CountingRunta.next_id = 0
    config = AppConfig(
        mock_mode=False,
        create_runta=runta,
        extract=mock_extract,
        timing=FAST,
        dashboard_url="https://dashboard.example.test",
        public_demo=demo,
        check_repo=lambda repo: repo,
        # The launch runs on the spot, so a test sees how it ended at once.
        run_in_background=lambda job: job(),
        now=clock,
    )
    # Cloud Run's own address: not localhost.
    return TestClient(create_app(config), base_url="https://tailor-api-xyz.a.run.app")


def launch(client, code=CODE):
    """POST /v1/launches as the Vercel page sends it: access code, fresh Idempotency-Key."""
    headers = {"Origin": VERCEL, "Sec-Fetch-Site": "cross-site", "Idempotency-Key": str(uuid.uuid4())}
    if code is not None:
        headers["Authorization"] = f"Bearer {code}"
    return client.post("/v1/launches", json={"fields": S_FIELDS}, headers=headers)


def ended(client, started) -> dict:
    """The launch as GET /v1/launches/{id} shows it, once it has ended."""
    assert started.status_code == 202, started.json()
    return client.get(f"/v1/launches/{started.json()['id']}").json()


def cleanup(client, token=TOKEN):
    return client.post("/v1/cleanup", json={}, headers={"Authorization": f"Bearer {token}"})


@pytest.fixture
def clock():
    return Clock()


# ----- Access code and kill switch -----


def test_launch_needs_the_right_access_code(clock):
    client = make_client(make_demo(), clock)
    assert launch(client, code=None).status_code == 401
    wrong = launch(client, code="wrong")
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "access_code_invalid"
    done = ended(client, launch(client))
    assert done["status"] == "succeeded"
    # Deleted 30 minutes after it was created, and the page is told when.
    assert done["deletes_at"] == (START + timedelta(minutes=30)).isoformat().replace("+00:00", "Z")


def test_guessing_the_code_is_limited_even_when_a_guess_is_right(clock):
    client = make_client(make_demo(), clock)
    for _ in range(5):
        launch(client, code="wrong")
    response = launch(client)  # the right code, but the visitor is out of tries for this minute
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
    assert 0 < int(response.headers["Retry-After"]) <= 60


def test_kill_switch_refuses_even_the_right_code(clock):
    client = make_client(make_demo(launch_enabled=False), clock)
    response = launch(client)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "launches_disabled"
    assert client.get("/v1/status", headers={"Origin": VERCEL}).json()["public_demo"]["launch_enabled"] is False


# ----- Caps -----


def test_three_launches_per_day_then_refused_until_the_next_day(clock):
    demo = make_demo()
    client = make_client(demo, clock)
    assert [launch(client).status_code for _ in range(3)] == [202, 202, 202]
    refused = launch(client)
    assert refused.status_code == 429
    assert refused.json()["error"] == {
        "code": "launch_cap_reached",
        "message": "This demo has created as many runtimes as it may today. Please try again tomorrow.",
        "retryable": True,
    }
    # 12:00 UTC: twelve hours until the daily cap starts again.
    assert int(refused.headers["Retry-After"]) == 12 * 3600 + 1
    assert client.get("/v1/status").json()["public_demo"]["launches_left"] == 0

    clock.now = START + timedelta(days=1)
    # Only the daily cap follows this clock. The code-attempt RateLimit uses real
    # time, and 5 tries is still within its 5-a-minute limit.
    assert launch(client).status_code == 202


def test_the_total_cap_says_there_is_no_point_retrying(clock):
    demo = make_demo(caps=Caps(per_day=3, total=1))
    client = make_client(demo, clock)
    assert launch(client).status_code == 202
    refused = launch(client)
    assert refused.json()["error"]["retryable"] is False
    assert "Retry-After" not in refused.headers


def test_a_failed_launch_still_counts(clock):
    class BrokenRunta(CountingRunta):
        def create_run(self, agent_id, prompt):
            raise RuntaApiError(500, None)

    demo = make_demo()
    client = make_client(demo, clock, runta=BrokenRunta)
    assert ended(client, launch(client))["status"] == "failed"
    assert demo.ledger.launches_left(START, demo.caps) == 2
    # The flow already deleted the half-set-up agent.
    assert CountingRunta.deleted == ["agent-1"]


# ----- Clean-up after 30 minutes -----


def test_cleanup_deletes_only_agents_older_than_30_minutes(clock):
    demo = make_demo()
    client = make_client(demo, clock)
    first = ended(client, launch(client))["agent_id"]
    clock.now = START + timedelta(minutes=10)
    second = ended(client, launch(client))["agent_id"]

    clock.now = START + timedelta(minutes=29)
    assert cleanup(client).json() == {"deleted": 0, "failed": 0}

    clock.now = START + timedelta(minutes=30)
    assert cleanup(client).json() == {"deleted": 1, "failed": 0}
    assert CountingRunta.deleted == [first]

    clock.now = START + timedelta(minutes=45)
    assert cleanup(client).json() == {"deleted": 1, "failed": 0}
    assert CountingRunta.deleted == [first, second]
    assert cleanup(client).json() == {"deleted": 0, "failed": 0}  # nothing is deleted twice


def test_cleanup_retries_an_agent_it_could_not_delete(clock):
    demo = make_demo()
    demo.ledger.record_agent("agent-stuck", START)
    clock.now = START + timedelta(minutes=31)

    class DownRunta(MockRunta):
        def delete_agent(self, agent_id):
            raise RuntaApiError(503, None)

    assert cleanup(make_client(demo, clock, runta=DownRunta)).json() == {"deleted": 0, "failed": 1}
    # Still on the list: the next run deletes it once Runta is back.
    assert cleanup(make_client(demo, clock)).json() == {"deleted": 1, "failed": 0}


def test_cleanup_needs_the_token(clock):
    client = make_client(make_demo(), clock)
    assert client.post("/v1/cleanup", json={}).status_code == 403
    assert cleanup(client, token="nope").status_code == 403


# ----- Who may call the API -----


def test_only_the_vercel_page_may_call_from_a_browser(clock):
    client = make_client(make_demo(), clock)
    ours = {"Origin": VERCEL, "Sec-Fetch-Site": "cross-site"}
    other = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}
    assert client.get("/v1/status", headers=ours).status_code == 200
    assert client.get("/v1/status", headers=other).status_code == 403


def test_browser_preflight_is_answered_for_vercel_only(clock):
    client = make_client(make_demo(), clock)
    ask = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
    ok = client.options("/v1/chat", headers={"Origin": VERCEL, **ask})
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == VERCEL
    refused = client.options("/v1/chat", headers={"Origin": "https://evil.example", **ask})
    assert "access-control-allow-origin" not in refused.headers


def test_no_page_is_served_by_the_public_api(clock):
    assert make_client(make_demo(), clock).get("/").status_code == 404


# ----- Chat limit -----


def test_chat_is_limited_per_visitor_per_minute(clock):
    client = make_client(make_demo(chat_limit=RateLimit(per_minute=2, per_day=300)), clock)

    def say(ip):
        return client.post("/v1/chat", json={"message": "hello"}, headers={"X-Forwarded-For": ip})

    assert [say("1.1.1.1").status_code for _ in range(3)] == [200, 200, 429]
    assert say("2.2.2.2").status_code == 200  # another visitor is not affected


def test_rate_limit_counts_per_day_and_resets_each_minute():
    limit = RateLimit(per_minute=2, per_day=3)
    assert limit.refusal("a", now=0) is None
    assert limit.refusal("a", now=1) is None
    assert limit.refusal("a", now=2) is not None  # 2 a minute
    assert limit.refusal("a", now=61) is None  # a minute later: ok, and that is 3 today
    assert "today" in limit.refusal("b", now=62).message  # 3 a day for everyone together
    assert limit.refusal("b", now=86400 + 1) is None  # the next day


def test_visitor_is_the_last_forwarded_address():
    # A visitor can put anything first; Google's front end appends the real address.
    assert visitor_id("6.6.6.6, 9.9.9.9", "10.0.0.1") == "9.9.9.9"
    assert visitor_id(None, "10.0.0.1") == "10.0.0.1"


def test_the_docs_page_on_cloud_run_may_try_the_api(clock):
    # /v1/docs is served over https by Cloud Run, so its own Origin is https://<host>.
    client = make_client(make_demo(), clock)
    own = {"Origin": "https://tailor-api-xyz.a.run.app", "Sec-Fetch-Site": "same-origin"}
    assert client.post("/v1/plans", json={"fields": S_FIELDS}, headers=own).status_code == 200


def test_runta_is_asked_to_shut_down_and_delete_each_demo_agent(clock):
    asked = []

    class RecordingRunta(CountingRunta):
        def patch_runtime_policy(self, runtime_id, expected_revision, patch):
            asked.append(patch)
            return super().patch_runtime_policy(runtime_id, expected_revision, patch)

    client = make_client(make_demo(), clock, runta=RecordingRunta)
    assert ended(client, launch(client))["status"] == "succeeded"
    # 25 minutes to shutdown, then 5 to deletion: 30 in all, like the clean-up job.
    assert asked[0]["auto_shutdown_policy"] == {"mode": "enabled", "after_seconds": 1500}
    assert asked[0]["auto_delete_policy"] == {"mode": "enabled", "after_seconds": 300}
    status = client.get("/v1/status").json()["public_demo"]
    assert (status["shutdown_after_minutes"], status["delete_after_minutes"]) == (25, 30)
