"""Checks that run on every request before any route sees it.

The server can create billable resources in the user's Runta account, so it must
only ever act for the page it serves itself, never for another website that
happens to be open in the same browser.
"""

from fastapi import Request

MAX_BODY_BYTES = 10_000


def is_addressed_to_localhost(request: Request) -> bool:
    """True when the Host header is localhost or 127.0.0.1.

    A malicious website can point its own domain name at 127.0.0.1 ("DNS
    rebinding"). Its requests would then carry that other name in Host, and are
    rejected here.
    """
    hostname = request.headers.get("host", "").rsplit(":", 1)[0]
    return hostname in ("localhost", "127.0.0.1")


def is_from_our_page(request: Request, allowed_origin: str | None = None) -> bool:
    """True when an API request comes from our own page.

    Non-browser tools such as curl or the tests send none of these headers and
    are allowed. For browsers:
    - Every request is labelled with Sec-Fetch-Site; anything but "same-origin"
      was started by another site.
    - Cross-site POSTs carry an Origin header; it must be our own address.
    - A plain HTML form cannot send JSON, so POSTs must be JSON.

    The public deploy serves the page from Vercel and this API from Cloud Run, two
    different sites. There `allowed_origin` is the Vercel address: requests from
    that one other site are allowed, and from no other.
    """
    origin = request.headers.get("origin")
    from_allowed_site = allowed_origin is not None and origin == allowed_origin

    site = request.headers.get("sec-fetch-site")
    if site is not None and site != "same-origin" and not from_allowed_site:
        return False

    # Our own address, by either scheme: Cloud Run serves https, and its /v1/docs page
    # sends that as its Origin (the server itself only sees plain http behind Google).
    host = request.headers.get("host")
    own_origins = {f"http://{host}", f"https://{host}"}
    if origin is not None and origin not in own_origins and not from_allowed_site:
        return False

    if request.method == "POST":
        return request.headers.get("content-type", "").startswith("application/json")
    return True


def has_small_body(request: Request) -> bool:
    """True when the request states a body size within the limit.

    Browsers always send Content-Length for our JSON posts. A request without it
    could be of any size, so it is refused too.
    """
    content_length = request.headers.get("content-length", "")
    return content_length.isdigit() and int(content_length) <= MAX_BODY_BYTES
