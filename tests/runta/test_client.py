"""The Runta client against a fake transport. Bodies are copied from real responses seen on 2026-12-05.

httpx.MockTransport answers the requests in memory, so nothing touches the network.
"""

import json

import httpx
import pytest

from backend.runta.client import RuntaApiError, RuntaClient

TOKEN = "test-token-not-real"


def client_answering(status: int, body: str):
    """Returns (client, requests): the client always gets this answer; requests records what it sent."""
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, text=body)

    return RuntaClient("https://api.example.test/", TOKEN, transport=httpx.MockTransport(handler)), requests


def test_sends_the_bearer_token_and_reads_a_bare_list():
    client, requests = client_answering(200, '{"model_providers":[{"id":"provider-1"}]}')
    assert client.list_model_providers() == [{"id": "provider-1"}]
    assert str(requests[0].url) == "https://api.example.test/v2/model-providers"
    assert requests[0].headers["authorization"] == f"Bearer {TOKEN}"


def test_create_agent_asks_for_a_fresh_runtime():
    client, requests = client_answering(201, '{"id":"a1","runtime_id":"a1","status":"pending"}')
    assert client.create_agent("my-agent", "provider-1")["runtime_id"] == "a1"
    assert json.loads(requests[0].content) == {
        "name": "my-agent",
        "model_provider": {"type": "managed", "id": "provider-1"},
        "runtime": {"type": "fresh"},
    }


def test_patch_sends_the_revision_and_unwraps_the_data_envelope():
    client, requests = client_answering(200, '{"data":{"id":"r1","revision":3,"idle_policy":{"mode":"disabled"}}}')
    runtime = client.patch_runtime_policy("r1", 2, {"idle_policy": {"mode": "disabled"}})
    assert runtime["revision"] == 3
    assert requests[0].method == "PATCH"
    assert str(requests[0].url) == "https://api.example.test/v2/runtimes/r1?expected_revision=2"


def test_token_savings_is_filtered_by_runtime():
    client, requests = client_answering(200, '{"data":{"events":[],"summary":{"applied_events":0}}}')
    assert client.get_token_savings("r1")["events"] == []
    assert requests[0].url.params["runtime_id"] == "r1"


def test_delete_agent_also_deletes_the_runtime_and_accepts_an_empty_202():
    client, requests = client_answering(202, "")
    client.delete_agent("a1")
    assert requests[0].method == "DELETE"
    assert str(requests[0].url) == "https://api.example.test/v2/agents/a1?delete_runtime=true"


def test_ids_cannot_change_the_request_path():
    client, requests = client_answering(200, '{"data":{}}')
    client.get_runtime("../agents/x?y=1")
    assert requests[0].url.raw_path == b"/v2/runtimes/..%2Fagents%2Fx%3Fy%3D1"


def test_json_error_keeps_status_and_code_but_not_the_server_text():
    body = '{"error":{"code":"invalid_argument","message":"unknown field resources.disk_gib"},"request_id":"01a"}'
    client, _ = client_answering(422, body)
    with pytest.raises(RuntaApiError) as caught:
        client.get_runtime("r1")
    assert (caught.value.status, caught.value.code) == (422, "invalid_argument")
    assert str(caught.value) == "Runta API error (HTTP 422, invalid_argument)"


@pytest.mark.parametrize(("status", "body"), [(403, "Unauthenticated"), (504, "error code: 504")])
def test_plain_text_errors_seen_in_practice_are_handled(status, body):
    client, _ = client_answering(status, body)
    with pytest.raises(RuntaApiError) as caught:
        client.list_model_providers()
    assert caught.value.code is None
    assert str(caught.value) == f"Runta API error (HTTP {status})"
