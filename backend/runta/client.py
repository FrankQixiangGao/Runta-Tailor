"""A small client for the Runta endpoints this project uses.

Every call here was first tried by hand against the real API on 2026-12-05
("the API test" below), and is written in exactly the form that worked.

Why plain HTTP and not Runta's Python SDK: the SDK covers runtimes, files, secrets,
checkpoints and egress. This flow mostly needs agents, runs, model providers and
token savings, which the SDK does not list. Using one tool for every call, in
exactly the form the API test verified, is simpler to read and to trust.

The base URL and token are passed in. This file never reads the environment.

Quirks seen in the API test that this client handles:
- Envelopes differ: runtimes and token data are wrapped in {"data": ...};
  agents, runs and model providers are bare objects.
- Errors can be JSON ({"error": {"code", "message"}, "request_id"}) or plain text
  (a request with no token gets 403 "Unauthenticated"; a gateway 504 is plain text).
- Delete is asynchronous: 202 means "accepted", the agent disappears seconds later.
"""

from urllib.parse import quote

import httpx

# Give up on any single request after this long, so a stuck connection cannot
# hang the whole flow.
REQUEST_TIMEOUT_SECONDS = 30


class RuntaApiError(Exception):
    """Any non-2xx response from Runta."""

    def __init__(self, status: int, code: str | None):
        self.status = status
        self.code = code
        super().__init__(self.safe_summary())

    def safe_summary(self) -> str:
        """A short description built only from the status and the error code.

        The response body is raw server text of any length, so it is deliberately
        not kept: this summary is safe to log and to show a user.
        """
        code = f", {self.code}" if self.code else ""
        return f"Runta API error (HTTP {self.status}{code})"


class RuntaClient:
    def __init__(self, base_url: str, token: str, transport: httpx.BaseTransport | None = None):
        """`transport` is only for tests: it lets them answer requests without a network."""
        if not base_url or not token:
            raise ValueError("RuntaClient needs a base_url and a token")
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=REQUEST_TIMEOUT_SECONDS,
            transport=transport,
        )

    def list_model_providers(self) -> list[dict]:
        """GET /v2/model-providers. An empty list means none is configured."""
        return self._request("GET", "/v2/model-providers")["model_providers"]

    def create_agent(self, name: str, model_provider_id: str) -> dict:
        """POST /v2/agents with a fresh runtime. The agent id equals its runtime id.

        The runtime Runta creates is NOT budget-configured (2 vCPU, no idle policy,
        no shutdown, token saving off); follow with patch_runtime_policy.
        """
        body = {
            "name": name,
            "model_provider": {"type": "managed", "id": model_provider_id},
            "runtime": {"type": "fresh"},
        }
        return self._request("POST", "/v2/agents", json=body)

    def get_runtime(self, runtime_id: str) -> dict:
        """GET /v2/runtimes/{id}. Used to wait for "running" and to read `revision`."""
        return self._request("GET", f"/v2/runtimes/{quote(runtime_id, safe='')}")["data"]

    def patch_runtime_policy(self, runtime_id: str, expected_revision: int, patch: dict) -> dict:
        """PATCH /v2/runtimes/{id}?expected_revision=N. Returns the updated runtime.

        Only policy fields were verified in the API test (idle, auto-shutdown, token saving).
        """
        return self._request(
            "PATCH",
            f"/v2/runtimes/{quote(runtime_id, safe='')}",
            params={"expected_revision": expected_revision},
            json=patch,
        )["data"]

    def create_run(self, agent_id: str, prompt: str) -> dict:
        """POST /v2/agents/{id}/runs. Returns the run with status "queued"."""
        return self._request("POST", f"/v2/agents/{quote(agent_id, safe='')}/runs", json={"prompt": prompt})

    def get_run(self, agent_id: str, run_id: str) -> dict:
        """GET /v2/agents/{id}/runs/{run_id}. Poll it until the run is done."""
        return self._request("GET", f"/v2/agents/{quote(agent_id, safe='')}/runs/{quote(run_id, safe='')}")

    def get_token_savings(self, runtime_id: str) -> dict:
        """GET /v2/token-savings?runtime_id=... What Runta's proxy removed.

        Only the first page (100 events) is read: the API test never showed how paging works.
        """
        return self._request("GET", "/v2/token-savings", params={"runtime_id": runtime_id, "page_size": 100})["data"]

    def delete_agent(self, agent_id: str) -> None:
        """DELETE /v2/agents/{id}?delete_runtime=true. 202 = accepted, not yet gone.

        The flow uses it to clean up after itself when setup fails half-way.
        """
        self._request("DELETE", f"/v2/agents/{quote(agent_id, safe='')}", params={"delete_runtime": "true"})

    def _request(self, method: str, path: str, **kwargs) -> dict:
        response = self._http.request(method, path, **kwargs)
        if not response.is_success:
            raise RuntaApiError(response.status_code, _error_code(response))
        # A delete answers 202 with an empty body.
        return response.json() if response.content else {}


def _error_code(response: httpx.Response) -> str | None:
    """Reads error.code from a JSON error body. Plain-text errors have none."""
    try:
        code = response.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None
    # Keep it only if it looks like a code ("invalid_argument"), not free text.
    is_code = isinstance(code, str) and len(code) <= 40 and code.replace("_", "").isalpha()
    return code if is_code else None
