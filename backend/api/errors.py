"""How every API error looks, so the page (and anyone reading /v1/docs) can rely on one shape:

    HTTP 429
    Retry-After: 42
    {"error": {"code": "rate_limited", "message": "Too many requests...", "retryable": true}}

- `code` is for programs: the page decides what to do from it, never from the text.
- `message` is for people: safe to show, never raw text from Runta or Anthropic.
- `retryable` says whether sending the same request again later can succeed.
- `Retry-After` (seconds), when we know how long to wait.

The codes:

    invalid_request          400  the body or a header is malformed
    message_empty            400  the chat message is blank
    message_too_long         400
    idempotency_key_missing  400  POST /v1/launches needs an Idempotency-Key header
    repo_url_invalid         400  the repo link is not https://github.com/owner/repo
    access_code_invalid      401  public demo: wrong or missing access code
    forbidden                403  not our page, or a wrong clean-up token
    not_found                404  no launch with this id
    repo_not_found           404  no public GitHub repo at that link
    route_not_found          404  no such endpoint
    method_not_allowed       405
    idempotency_key_reused   422  the same key was sent with a different plan
    message_unreadable       422  the chat could not read the message
    repo_too_large           422  the repo is over the size limit (repos.py)
    no_model_provider        409  the Runta account has no model provider
    request_too_large        413
    rate_limited             429  too many requests from this visitor, or today
    launch_cap_reached       429  public demo: no launches left for now
    github_rate_limited      429  GitHub limits how often the demo may check repos
    runta_unavailable        502  Runta did not answer, or refused
    model_unavailable        502  Claude did not answer
    github_unavailable       502  GitHub did not answer about the repo
    launches_disabled        503  public demo: the kill switch is on
    internal_error           500  a bug

And in the `error` of a failed launch (GET /v1/launches/{id}), which is not an HTTP error:

    launch_interrupted            the server stopped while the launch ran
    no_model_provider, runta_unavailable, internal_error   as above
"""

from fastapi.responses import JSONResponse


class ApiError(Exception):
    """An error that becomes the JSON answer above. Its message must be safe to show."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        retryable: bool = False,
        retry_after: int | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable
        self.retry_after = retry_after

    def body(self) -> dict:
        """The `error` object, as the API returns it (also stored with a failed launch)."""
        return {"code": self.code, "message": self.message, "retryable": self.retryable}

    def response(self) -> JSONResponse:
        headers = {"Retry-After": str(self.retry_after)} if self.retry_after is not None else None
        return JSONResponse({"error": self.body()}, status_code=self.status, headers=headers)
