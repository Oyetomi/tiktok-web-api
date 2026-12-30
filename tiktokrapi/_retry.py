"""Decides which failed requests are safe to send again (shared by the sync and async transports).

Reads can always be repeated. An action (any other method) is only repeated when TikTok cannot
have carried it out, because repeating a comment that did go through would post it twice.
"""
from __future__ import annotations

LOGIN_FIRST = 2483  # "Please login your account first", with nothing else in the answer
TRANSIENT_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})

_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# curl codes for "no connection was made": proxy lookup, host lookup, connect, TLS, proxy handshake.
_NEVER_SENT = frozenset({5, 6, 7, 35, 97})


def is_repeatable(method: str) -> bool:
    return method.upper() in _READ_METHODS


def retry_status(status: int, *, repeatable: bool) -> bool:
    """Whether to retry after this HTTP status. A 429 means the request was turned away."""
    return status == 429 or (repeatable and status in TRANSIENT_HTTP_STATUSES)


def retry_error(exc: Exception, *, repeatable: bool) -> bool:
    """Whether to retry after a transport error, which can also hit after TikTok got the request."""
    return repeatable or getattr(exc, "code", None) in _NEVER_SENT
