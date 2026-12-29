"""Event handlers for TikTok LIVE, on top of `stream_live_events()`.

    live = client.live_listener("gbnews")

    @live.on("chat")
    def show(event):
        print(event.user.username, event.chat.content)

    live.run()
"""
from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar

from ._live_engine import LiveReconnect
from .webcast_proto import EVENT_KINDS, LiveEvent

if TYPE_CHECKING:
    from .async_client import AsyncClient
    from .mixins.live import LiveMixin

Handler = TypeVar("Handler", bound=Callable[[Any], Any])

_KINDS = (*EVENT_KINDS, "all", "reconnect")


class _Listener:
    def __init__(self, target: str, options: dict[str, Any]):
        self.target = target
        self._options = options
        self._handlers: dict[str, list[Callable[[Any], Any]]] = {}
        self._stopped = False

    def on(self, *kinds: str) -> Callable[[Handler], Handler]:
        """Register a handler for one or more kinds of event.

        Kinds: `chat`, `gift`, `like`, `join`, `follow`, `share`, `viewers`, `pause`, `resume`,
        `end`, `other`, and `all`. These handlers get a `LiveEvent`. `reconnect` handlers get a
        `LiveReconnect` whenever the connection drops.

        `gift` handlers run once per gift, when it is complete. `all` handlers also see the
        updates that arrive while a combo is still going.
        """
        unknown = [k for k in kinds if k not in _KINDS]
        if unknown or not kinds:
            problem = f"unknown event kind {unknown[0]!r}" if unknown else "no event kind given"
            raise ValueError(f"{problem}; choose from: {', '.join(_KINDS)}")

        def register(handler: Handler) -> Handler:
            for kind in kinds:
                self._handlers.setdefault(kind, []).append(handler)
            return handler

        return register

    def stop(self) -> None:
        """Make `run()` return within about a second. Safe to call from a handler or a thread."""
        self._stopped = True

    def _handlers_for(self, event: LiveEvent) -> list[Callable[[Any], Any]]:
        everything = self._handlers.get("all", [])
        if event.gift is not None and not event.gift.is_final:
            return everything
        return [*self._handlers.get(event.kind, []), *everything]

    def _stream_options(self) -> dict[str, Any]:
        self._stopped = False
        return {**self._options, "stop": lambda: self._stopped}


class LiveListener(_Listener):
    """Runs handlers for one LIVE. Create it with `client.live_listener(...)`."""

    def __init__(self, client: LiveMixin, target: str, **options: Any):
        super().__init__(target, options)
        self._client = client

    def _notify(self, retry: LiveReconnect) -> None:
        for handler in self._handlers.get("reconnect", []):
            handler(retry)

    def run(self) -> bool:
        """Block and call handlers as events arrive.

        Returns True when the LIVE ended, or False when `stop()` or a limit ended the run.
        Raises `NotLive` if the user is not LIVE, and `LiveDisconnected` if the connection was
        lost for good. An exception in a handler stops the run.
        """
        ended = False
        for event in self._client.stream_live_events(
            self.target, on_reconnect=self._notify, **self._stream_options()
        ):
            ended = event.ended
            for handler in self._handlers_for(event):
                handler(event)
        return ended


class AsyncLiveListener(_Listener):
    """Like `LiveListener`, for `AsyncClient`. Handlers can be plain or `async` functions."""

    def __init__(self, client: AsyncClient, target: str, **options: Any):
        super().__init__(target, options)
        self._client = client

    async def _notify(self, retry: LiveReconnect) -> None:
        for handler in self._handlers.get("reconnect", []):
            await _finish(handler(retry))

    async def run(self) -> bool:
        """Call handlers as events arrive. See `LiveListener.run`."""
        ended = False
        async for event in self._client.stream_live_events(
            self.target, on_reconnect=self._notify, **self._stream_options()
        ):
            ended = event.ended
            for handler in self._handlers_for(event):
                await _finish(handler(event))
        return ended


async def _finish(result: Any) -> None:
    if inspect.isawaitable(result):
        await result
