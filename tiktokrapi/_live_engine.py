"""Connection rules for LIVE streaming, shared by the sync and async services. No I/O here.

TikTok replays recent messages when a socket is reopened at the last position it was read to, so
a short drop loses nothing. It keeps about the last 50 seconds; after a longer drop, whatever is
older than that is gone.
`fresh()` drops the overlap.
"""
from __future__ import annotations

import asyncio
import random
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from curl_cffi import CurlError
from curl_cffi.const import CurlECode, CurlWsFlag

from . import exceptions
from .endpoints import live as ep_live
from .webcast_proto import (
    CONTROL_ENDED,
    METHOD_CONTROL,
    LiveEvent,
    WebcastCommonData,
    WebcastControlEvent,
    WebcastFetchResult,
    decode_push_frame,
    decode_push_frame_payload,
)

_SEEN_LIMIT = 20_000  # enough to cover any replay without growing for as long as the LIVE runs
_STABLE_AFTER = 10.0  # a connection that lasted this long clears the failed-attempt count
_QUIET_CHECK = 30.0  # a LIVE room sends viewer counts every few seconds; ask if it is over
_MAX_DELAY = 30.0


class ConnectionDropped(Exception):
    """The current connection is unusable. Internal: callers see `LiveDisconnected`."""


# What can go wrong on the network while a stream is running. TikTok answers 403 when it is
# limiting a connection, so `AuthError` is worth another try here.
DROPS = (
    ConnectionDropped,
    CurlError,
    OSError,
    asyncio.TimeoutError,
    exceptions.AuthError,
    exceptions.InvalidResponse,
    exceptions.NetworkError,
    exceptions.RateLimited,
    exceptions.SignatureError,
    exceptions.SignerError,  # a remote `HttpSigner` drops out along with the network
)


# What `recv()` raises for a timeout or a dead connection; anything else is a bug and should surface.
RECV_ERRORS = (CurlError, OSError, RuntimeError, asyncio.TimeoutError)


@dataclass(frozen=True)
class LiveReconnect:
    """The connection dropped and will be reopened after `delay` seconds."""

    attempt: int
    delay: float
    error: Exception


@dataclass(frozen=True)
class SocketMessage:
    log_id: int
    batch: WebcastFetchResult


class StreamState:
    """Everything one stream has to remember between connections."""

    _lost: type[exceptions.NetworkError] = exceptions.LiveDisconnected
    _what = "the LIVE"

    def __init__(
        self,
        *,
        max_events: int = 0,
        duration_s: float = 0.0,
        max_reconnects: int | None = 10,
        stop: Callable[[], bool] | None = None,
        closed: Callable[[], bool] = lambda: False,
    ):
        self.cursor = ""
        self.internal_ext = ""
        self.over = False
        self._max_events = max_events
        self._count = 0
        self._deadline = time.monotonic() + duration_s if duration_s > 0 else None
        self._max_reconnects = max_reconnects
        self._stop = stop
        self._closed = closed
        self._seen: OrderedDict[Hashable, None] = OrderedDict()
        self._failures = 0
        self.connected(0)

    # --- when to stop ---

    def finished(self) -> bool:
        """Whether the LIVE is over, a limit was reached, or the caller stopped or closed the client."""
        return (
            self.over
            or self._closed()
            or (0 < self._max_events <= self._count)
            or (self._deadline is not None and time.monotonic() >= self._deadline)
            or (self._stop is not None and self._stop())
        )

    # --- events ---

    def _is_new(self, event: LiveEvent) -> bool:
        return self._first_time(event.msg_id)

    def _first_time(self, key: Hashable) -> bool:
        if not key:
            return True
        if key in self._seen:
            return False
        self._seen[key] = None
        if len(self._seen) > _SEEN_LIMIT:
            self._seen.popitem(last=False)
        return True

    def fresh(self, events: Iterable[LiveEvent]) -> Iterator[LiveEvent]:
        """Yield events not seen before, up to the end of the LIVE or the caller's limit."""
        for event in events:
            if self.finished():
                return
            if self._is_new(event):
                self._count += 1
                self.over = event.ended
                yield event

    def skip(self, events: Iterable[LiveEvent]) -> None:
        for event in events:
            self._is_new(event)

    def move_to(self, batch: WebcastFetchResult) -> None:
        """Remember how far we have read. Call it only after the batch's events were handed over."""
        if batch.cursor:
            self.cursor, self.internal_ext = batch.cursor, batch.internal_ext

    # --- the open connection ---

    def connected(self, heartbeat_ms: int) -> None:
        now = time.monotonic()
        self._heartbeat_every = max((heartbeat_ms or 10_000) / 1000.0, 5.0)
        self._connected_at = self._heard_at = self._active_at = self._beat_at = now

    def heartbeat_due(self) -> bool:
        now = time.monotonic()
        if now - self._beat_at < self._heartbeat_every:
            return False
        self._beat_at = now
        return True

    def wait(self, longest: float) -> float:
        """How long to wait for the next message before something else needs doing."""
        now = time.monotonic()
        waits = [longest, self._beat_at + self._heartbeat_every - now]
        if self._deadline is not None:
            waits.append(self._deadline - now)
        if self._stop is not None:
            waits.append(0.5)
        return max(0.05, min(waits))

    def read(self, raw: bytes, flags: int) -> SocketMessage | None:
        """Decode one socket message. Heartbeat replies and unknown frames return None."""
        self.heard(flags)
        try:
            frame = decode_push_frame(raw)
        except (ValueError, IndexError):
            return None
        batch = decode_push_frame_payload(frame)
        if batch is None:
            return None
        if batch.events:
            self._active_at = time.monotonic()
        return SocketMessage(frame.log_id, batch)

    def heard(self, flags: int) -> None:
        """Note that something arrived, so the connection is alive; raise if it was a goodbye."""
        if flags & CurlWsFlag.CLOSE:
            raise ConnectionDropped("TikTok closed the connection")
        now = time.monotonic()
        self._heard_at = now
        if now - self._connected_at >= _STABLE_AFTER:
            self._failures = 0

    def polled(self, batch: WebcastFetchResult) -> None:
        """Note a successful poll, which stands in for a socket message."""
        self._failures = 0
        if batch.events:
            self._active_at = time.monotonic()

    def check_timeout(self, exc: Exception) -> None:
        """Return if nothing arrived in time; raise if the connection is gone.

        TikTok answers every heartbeat, so a long silence means the connection is dead even
        though no error was reported (after a laptop sleeps, for example).
        """
        timed_out = (
            isinstance(exc, (TimeoutError, asyncio.TimeoutError))
            or getattr(exc, "code", None) == CurlECode.OPERATION_TIMEDOUT
        )
        if not timed_out:
            raise ConnectionDropped(str(exc) or type(exc).__name__) from exc
        if time.monotonic() - self._heard_at > 3 * self._heartbeat_every:
            raise ConnectionDropped("TikTok stopped answering") from exc

    def should_check_room(self) -> bool:
        """True when no events came for a while. An ended room can stay connected and silent."""
        now = time.monotonic()
        if now - self._active_at < _QUIET_CHECK:
            return False
        self._active_at = now
        return True

    # --- reconnecting ---

    def next_try(self, error: Exception) -> LiveReconnect:
        """Plan the next attempt, or raise `LiveDisconnected` when there are none left."""
        limit = self._max_reconnects
        if limit is not None and self._failures >= limit:
            tries = f" after {limit} {'try' if limit == 1 else 'tries'}" if limit else ""
            reason = str(error) or type(error).__name__
            raise self._lost(f"the connection to {self._what} was lost{tries}: {reason}") from error
        delay = min(2.0 ** min(self._failures, 10), _MAX_DELAY) * random.uniform(0.8, 1.2)
        self._failures += 1
        return LiveReconnect(self._failures, delay, error)

    def naps(self, seconds: float) -> Iterator[float]:
        """Split a wait into short sleeps, so a limit or `stop` takes effect promptly."""
        until = time.monotonic() + seconds
        while not self.finished() and (left := until - time.monotonic()) > 0:
            yield min(left, 0.5)


def end_event(room_id: str) -> LiveEvent:
    """The event for a LIVE that ended without TikTok's own message reaching us."""
    common = WebcastCommonData(method=METHOD_CONTROL, room_id=int(room_id))
    control = WebcastControlEvent(common=common, action=CONTROL_ENDED)
    return LiveEvent(method=METHOD_CONTROL, control=control)


def socket_url(
    handshake: WebcastFetchResult, state: StreamState, room_id: str, *, device: Any, ua: str
) -> str:
    """The socket address for this handshake, resuming from where `state` has read to."""
    return ep_live.webcast_ws_url(
        push_server=handshake.push_server,
        room_id=room_id,
        cursor=state.cursor,
        internal_ext=state.internal_ext,
        route_params=handshake.route_params,
        heartbeat_duration=handshake.heartbeat_duration,
        ua=ua,
        app_language=getattr(device, "app_language", "en"),
        browser_language=getattr(device, "browser_language", "en-US"),
        browser_platform=getattr(device, "browser_platform", "MacIntel"),
        tz_name=getattr(device, "tz_name", "UTC"),
        screen_width=getattr(device, "screen_width", 1440),
        screen_height=getattr(device, "screen_height", 900),
    )
