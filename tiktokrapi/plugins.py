"""Pluggable & detachable extension primitives for tiktokrapi.

Every component (signer, session store, proxy pool, request/response plugins) can be
attached via `Client(...)` or `.use(...)` and detached cleanly at runtime.
"""
from __future__ import annotations

import asyncio
import itertools
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from .settings import ClientSettings

if TYPE_CHECKING:
    from . import Client


@runtime_checkable
class SignerProtocol(Protocol):
    """Protocol for any pluggable URL/body signer (local Node worker, remote service, mock)."""

    ua: str

    def sign(
        self,
        url: str,
        *,
        body: str = "",
        counters: dict[str, Any] | None = None,
        ubcode: int = 8,
    ) -> str: ...

    def close(self) -> None: ...


@runtime_checkable
class SessionStore(Protocol):
    """Protocol for pluggable session persistence (local JSON, Redis, Postgres, S3, memory)."""

    def load(self) -> ClientSettings | None: ...

    def save(self, settings: ClientSettings) -> None: ...


class FileSessionStore:
    """Atomic JSON file-backed `SessionStore`."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> ClientSettings | None:
        if not self.path.exists():
            return None
        return ClientSettings.load(self.path)

    def save(self, settings: ClientSettings) -> None:
        settings.dump(self.path)


class MemorySessionStore:
    """In-memory `SessionStore` (ideal for tests, serverless, or ephemeral sessions)."""

    def __init__(self, initial: ClientSettings | None = None):
        self._settings = initial.model_copy(deep=True) if initial else None

    def load(self) -> ClientSettings | None:
        return self._settings.model_copy(deep=True) if self._settings else None

    def save(self, settings: ClientSettings) -> None:
        self._settings = settings.model_copy(deep=True)


class ProxyPool:
    """Thread-safe pluggable proxy rotator (`round_robin` or `on_error`).

    Set `sticky_when_authenticated=True` to prevent per-request IP hopping when
    a client holds a logged-in TikTok session (mirrors instagrapi's best practice
    of pinning one proxy per authenticated account while rotating freely for
    anonymous scraping).
    """

    def __init__(
        self,
        proxies: list[str],
        *,
        strategy: Literal["on_error", "round_robin"] = "on_error",
        sticky_when_authenticated: bool = False,
    ):
        cleaned = [p.strip() for p in proxies if p and p.strip()]
        if not cleaned:
            raise ValueError("ProxyPool requires at least one non-empty proxy URL")
        self._proxies = tuple(cleaned)
        self.strategy = strategy
        self.sticky_when_authenticated = sticky_when_authenticated
        self._lock = threading.Lock()
        self._cycle = itertools.cycle(self._proxies)
        self._current: str = next(self._cycle)

    @property
    def current(self) -> str:
        with self._lock:
            return self._current

    @property
    def proxies(self) -> tuple[str, ...]:
        return self._proxies

    def next(self) -> str:
        """Advance to the next proxy in the pool and return it."""
        with self._lock:
            self._current = next(self._cycle)
            return self._current

    def for_request(self, *, authenticated: bool = False) -> str:
        """Return proxy for an outgoing request according to `strategy`."""
        if self.strategy == "round_robin":
            if authenticated and self.sticky_when_authenticated:
                return self.current
            return self.next()
        return self.current


@dataclass
class RequestContext:
    """Mutable request metadata passed to plugin hooks."""

    method: str
    path: str
    params: dict[str, Any]
    headers: dict[str, str]
    body: str | None = None
    attempt: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


class Plugin:
    """Base class (optional — duck typing works too) for detachable Client plugins.

    Override any subset of:
      - `on_attach(client)` / `on_detach(client)`
      - `before_request(ctx)`
      - `after_response(ctx, response)`
      - `on_error(ctx, exc)`
      - `handle_exception(ctx, exc) -> bool` (return True to retry the request)
    """

    def on_attach(self, client: Client) -> None:
        pass

    def on_detach(self, client: Client) -> None:
        pass

    def before_request(self, ctx: RequestContext) -> None:
        pass

    def after_response(self, ctx: RequestContext, response: Any) -> None:
        pass

    def on_error(self, ctx: RequestContext, exc: Exception) -> None:
        pass

    def handle_exception(self, ctx: RequestContext, exc: Exception) -> bool:
        """Optional recovery hook (instagrapi-style). Return True to retry the request."""
        return False


class RateLimiterPlugin(Plugin):
    """Thread-safe token-bucket rate limiter plugin.

    Caps outgoing signed API requests to `requests_per_minute` with optional `burst`.
    """

    def __init__(self, requests_per_minute: float, *, burst: int = 1):
        if requests_per_minute <= 0:
            raise ValueError("requests_per_minute must be positive")
        if burst <= 0:
            raise ValueError("burst must be positive")
        self.rate = float(requests_per_minute) / 60.0  # tokens/sec
        self.capacity = float(burst)
        self._tokens = float(burst)
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def _take(self) -> float:
        """Take a token and return 0, or return the seconds until there is one."""
        with self._lock:
            now = time.monotonic()
            elapsed = max(0.0, now - self._last)
            self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
            self._last = now
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return 0.0
            return (1.0 - self._tokens) / self.rate

    def before_request(self, ctx: RequestContext) -> None:
        while (wait_s := self._take()) > 0:
            time.sleep(wait_s)

    async def before_request_async(self, ctx: RequestContext) -> None:
        """Used by the async client, so that waiting here does not hold up everything else."""
        while (wait_s := self._take()) > 0:
            await asyncio.sleep(wait_s)


@dataclass(frozen=True)
class RequestRecord:
    """One recorded request/response snapshot for `DebugRecorderPlugin`."""

    method: str
    path: str
    attempt: int
    status_code: int | None
    elapsed_ms: float
    body_preview: str = ""
    error: str = ""


class DebugRecorderPlugin(Plugin):
    """Thread-safe bounded ring buffer of recent requests (safe alternative to `client.last_json`)."""

    def __init__(self, max_entries: int = 50, *, preview_chars: int = 500):
        if max_entries <= 0:
            raise ValueError("max_entries must be positive")
        self.preview_chars = max(0, int(preview_chars))
        self._records: deque[RequestRecord] = deque(maxlen=max_entries)
        self._lock = threading.Lock()

    def before_request(self, ctx: RequestContext) -> None:
        ctx.extra["_debug_t0"] = time.monotonic()

    def after_response(self, ctx: RequestContext, response: Any) -> None:
        t0 = ctx.extra.get("_debug_t0")
        elapsed_ms = (time.monotonic() - t0) * 1000.0 if isinstance(t0, float) else 0.0
        text = getattr(response, "text", "") or ""
        rec = RequestRecord(
            method=ctx.method,
            path=ctx.path,
            attempt=ctx.attempt,
            status_code=getattr(response, "status_code", None),
            elapsed_ms=round(elapsed_ms, 2),
            body_preview=text[: self.preview_chars],
        )
        with self._lock:
            self._records.append(rec)

    def on_error(self, ctx: RequestContext, exc: Exception) -> None:
        t0 = ctx.extra.get("_debug_t0")
        elapsed_ms = (time.monotonic() - t0) * 1000.0 if isinstance(t0, float) else 0.0
        rec = RequestRecord(
            method=ctx.method,
            path=ctx.path,
            attempt=ctx.attempt,
            status_code=None,
            elapsed_ms=round(elapsed_ms, 2),
            error=f"{type(exc).__name__}: {exc}",
        )
        with self._lock:
            self._records.append(rec)

    @property
    def records(self) -> list[RequestRecord]:
        with self._lock:
            return list(self._records)

    @property
    def last(self) -> RequestRecord | None:
        with self._lock:
            return self._records[-1] if self._records else None

    def clear(self) -> None:
        with self._lock:
            self._records.clear()
