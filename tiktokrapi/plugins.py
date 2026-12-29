"""Pluggable & detachable extension primitives for tiktokrapi.

Every component (signer, session store, proxy pool, request/response plugins) can be
attached via `Client(...)` or `.use(...)` and detached cleanly at runtime.
"""
from __future__ import annotations

import itertools
import threading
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
    """Thread-safe pluggable proxy rotator (`round_robin` or `on_error`)."""

    def __init__(
        self,
        proxies: list[str],
        *,
        strategy: Literal["on_error", "round_robin"] = "on_error",
    ):
        cleaned = [p.strip() for p in proxies if p and p.strip()]
        if not cleaned:
            raise ValueError("ProxyPool requires at least one non-empty proxy URL")
        self._proxies = tuple(cleaned)
        self.strategy = strategy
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

    def for_request(self) -> str:
        """Return proxy for an outgoing request according to `strategy`."""
        if self.strategy == "round_robin":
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
