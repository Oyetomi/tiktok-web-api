"""Sans-I/O TikTok Web API request builders and response parsers.

All functions in `tiktokrapi.endpoints` perform zero network I/O. Both the
synchronous `HttpClient` and the native asynchronous `AsyncHttpClient` execute
the exact same `RequestSpec` definitions and response parsers, eliminating
sync/async drift.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RequestSpec:
    """Immutable description of one TikTok API HTTP call (Sans-I/O)."""

    path: str
    method: str = "GET"
    params: dict[str, Any] = field(default_factory=dict)
    from_page: str = "fyp"
    referer: str | None = None
    sign: bool = True
    body: str | None = None
    content_type: str | None = None
    cleanup: bool = False
    """Takes something back or makes it private, so no action limit may stop it."""


__all__ = ["RequestSpec"]
