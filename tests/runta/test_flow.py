"""The launch flow against the in-memory mock: what happens when a step fails."""

import httpx
import pytest

from backend.mock import MockRunta
from backend.planning.sizing import build_plan, parse_task_fields
from backend.runta import flow
from backend.runta.client import RuntaApiError

FAST = flow.Timing(poll_interval_seconds=0.001, timeout_seconds=0.05, savings_attempts=1)
PLAN = build_plan(parse_task_fields({"task_size": "S", "usage": "test", "runs_per_day": 1}))


class RecordingMock(MockRunta):
    """MockRunta that remembers which agents it was asked to delete."""

    def __init__(self):
        super().__init__()
        self.deleted = []

    def delete_agent(self, agent_id):
        self.deleted.append(agent_id)


def test_happy_path_applies_the_plans_policies_and_reports_savings():
    result = flow.launch(MockRunta(), PLAN, FAST)
    assert result.applied_idle_policy == PLAN.idle_policy
    assert result.applied_auto_shutdown_policy == PLAN.auto_shutdown_policy
    assert result.savings.saved_tokens == 5005
    assert result.savings.percent == pytest.approx(14.78, abs=0.01)


def test_deletes_the_agent_when_the_runtime_never_starts():
    class NeverStarts(RecordingMock):
        def get_runtime(self, runtime_id):
            return self._runtime("creating")

    api = NeverStarts()
    with pytest.raises(flow.LaunchError, match="Timed out") as caught:
        flow.launch(api, PLAN, FAST)
    assert api.deleted == [caught.value.agent_id]
    assert caught.value.delete_accepted is True


def test_deletes_the_agent_when_the_run_fails():
    class RunFails(RecordingMock):
        def get_run(self, agent_id, run_id):
            return {"id": run_id, "status": "failed"}

    api = RunFails()
    with pytest.raises(flow.LaunchError, match="did not finish"):
        flow.launch(api, PLAN, FAST)
    assert len(api.deleted) == 1


def test_one_temporary_error_while_polling_does_not_throw_the_setup_away():
    class OneHiccup(RecordingMock):
        calls = 0

        def get_runtime(self, runtime_id):
            self.calls += 1
            if self.calls == 1:
                raise RuntaApiError(504, None)  # seen exactly once against the real API
            if self.calls == 2:
                raise httpx.ReadTimeout("slow")
            return self._runtime("running")

    api = OneHiccup()
    assert flow.launch(api, PLAN, FAST).savings is not None
    assert api.deleted == []


def test_keeps_the_agent_when_only_reading_the_savings_fails():
    class SavingsDown(RecordingMock):
        def get_token_savings(self, runtime_id):
            raise RuntaApiError(500, None)

    api = SavingsDown()
    result = flow.launch(api, PLAN, FAST)
    assert api.deleted == []  # the run succeeded, so the agent must survive
    assert result.savings is None and result.savings_read_failed is True


def test_says_so_when_cleanup_fails_and_never_passes_server_text_on():
    class EverythingFails(MockRunta):
        def patch_runtime_policy(self, runtime_id, expected_revision, patch):
            raise RuntaApiError(422, "invalid_argument")

        def delete_agent(self, agent_id):
            raise RuntaApiError(500, None)

    with pytest.raises(flow.LaunchError) as caught:
        flow.launch(EverythingFails(), PLAN, FAST)
    assert caught.value.delete_accepted is False
    assert str(caught.value) == "Runta API error (HTTP 422, invalid_argument)."


@pytest.mark.parametrize(
    "unclear_failure",
    [httpx.ReadTimeout("no answer"), httpx.RemoteProtocolError("connection dropped"), RuntaApiError(504, None)],
)
def test_unconfirmed_create_is_reported_as_a_possible_orphan(unclear_failure):
    class CreateUnclear(RecordingMock):
        def create_agent(self, name, model_provider_id):
            raise unclear_failure

    api = CreateUnclear()
    with pytest.raises(flow.AgentMaybeCreatedError):
        flow.launch(api, PLAN, FAST)
    assert api.deleted == []  # there is no id to delete


def test_a_clear_refusal_to_create_means_no_agent_exists():
    class CreateRefused(RecordingMock):
        def create_agent(self, name, model_provider_id):
            raise RuntaApiError(422, "invalid_argument")

    with pytest.raises(RuntaApiError):
        flow.launch(CreateRefused(), PLAN, FAST)


def test_no_savings_events_means_no_savings():
    assert flow.summarize_savings({"events": []}) is None
