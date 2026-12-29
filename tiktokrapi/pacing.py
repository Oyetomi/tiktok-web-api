"""Space out requests, and keep an account's actions slow enough for a person to have done them.

Reads only follow `delay_range`. Actions (anything that changes something on TikTok) also wait for
each other, stop at an hourly and a daily limit, and stop for a day when TikTok shows it has noticed.
The history behind this is saved with the login, so it holds across scripts and commands.
"""
from __future__ import annotations

import asyncio
import contextlib
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from . import exceptions
from .settings import ActionHistory, ClientSettings, account_id
from .types import ActionResult

HOUR, DAY = 3600.0, 86400.0


@dataclass(frozen=True)
class ActionLimits:
    """How fast an account may act. TikTok does not publish its limits, so these are careful guesses."""

    gap: tuple[float, float] = (30.0, 90.0)
    """Shortest and longest pause between two actions, in seconds. Each pause is picked at random."""
    per_hour: int = 15
    per_day: int = 60
    pause_hours: float = 24.0
    """How long to stop after TikTok drops or refuses an action. 0 never stops."""

    def __post_init__(self) -> None:
        if not 0 <= self.gap[0] <= self.gap[1]:
            raise ValueError("gap must be (shortest, longest), in seconds")
        if self.per_hour < 1 or self.per_day < 1:
            raise ValueError("per_hour and per_day must be at least 1")
        if self.pause_hours < 0:
            raise ValueError("pause_hours cannot be negative")


DEFAULT_LIMITS = ActionLimits()


def next_slot(last: float | None, delay_range: tuple[float, float] | None) -> float:
    """When the next request may go out, on the monotonic clock.

    Counting from the last slot, not from now, keeps requests that start together apart.
    """
    now = time.monotonic()
    if last is None or not delay_range or delay_range[1] <= 0:
        return now
    low, high = delay_range
    return max(now, last) + random.uniform(max(0.0, low), max(low, high))


class ActionPacer:
    """Decides when an account may act next. Every client has one, as `client.actions`."""

    def __init__(
        self,
        limits: ActionLimits | None = None,
        history: ActionHistory | None = None,
        *,
        load: Callable[[], ActionHistory | None] | None = None,
        save: Callable[[], None] | None = None,
    ):
        self.limits = limits
        self.history = history.model_copy(deep=True) if history else ActionHistory()
        self.on_wait: Callable[[float], None] | None = None
        """Called with the seconds to wait before each pause, for example to tell the user."""
        self._load, self._save = load, save
        self._lock = threading.RLock()

    # --- what the caller can see and change

    @property
    def paused_until(self) -> datetime | None:
        """When actions may start again after a warning from TikTok. None when they are not paused."""
        with self._lock:
            until = self.history.paused_until
        return datetime.fromtimestamp(until) if self.limits and until > time.time() else None

    @property
    def paused_because(self) -> str:
        return self.history.paused_because if self.paused_until else ""

    def count(self, seconds: float) -> int:
        """How many actions went out in the last `seconds`."""
        with self._lock:
            return sum(t > time.time() - seconds for t in self.history.times)

    def pause(self, reason: str) -> None:
        """Stop acting for `limits.pause_hours`."""
        if self.limits is None or not self.limits.pause_hours:
            return
        self._set_pause(time.time() + self.limits.pause_hours * HOUR, reason)

    def resume(self) -> None:
        """End a pause early."""
        self._set_pause(0.0, "")

    def _set_pause(self, until: float, reason: str) -> None:
        with self._lock:
            self.sync()
            self.history.paused_until = until
            self.history.paused_because = reason
            self.history.pause_changed = time.time()
            self._write()

    # --- taking turns

    def wait(self, *, cleanup: bool = False) -> None:
        """Wait for this action's turn. Raises `ActionPaused` if it may not go out at all.

        `cleanup` is for taking something back: it keeps its distance, but no limit or pause stops it.
        """
        slot = self._take(cleanup)
        if slot is None:
            return
        try:
            time.sleep(self._announce(slot))
            self._check_pause(cleanup)
        except BaseException:
            self._give_back(slot)
            raise

    async def wait_async(self, *, cleanup: bool = False) -> None:
        """`wait()` for the async client."""
        slot = self._take(cleanup)
        if slot is None:
            return
        try:
            await asyncio.sleep(self._announce(slot))
            self._check_pause(cleanup)  # an action that went out in the meantime may have ended this
        except BaseException:
            self._give_back(slot)
            raise

    def _announce(self, slot: float) -> float:
        delay = max(0.0, slot - time.time())
        if delay >= 1 and self.on_wait is not None:
            self.on_wait(delay)
        return delay

    def _take(self, cleanup: bool) -> float | None:
        if self.limits is None:
            return None
        with self._lock:
            self.sync()
            self._check_pause(cleanup)
            now = time.time()
            times = self.history.times = sorted(t for t in self.history.times if now - DAY < t < now + DAY)
            slot = max(now, times[-1] + random.uniform(*self.limits.gap)) if times else now
            if not cleanup:
                for limit, span, name in (
                    (self.limits.per_hour, HOUR, "hour"), (self.limits.per_day, DAY, "day"),
                ):
                    recent = [t for t in times if t > slot - span]
                    if len(recent) >= limit:
                        free = datetime.fromtimestamp(recent[-limit] + span)
                        raise exceptions.ActionPaused(
                            f"This account has reached its limit of {limit} actions in one {name}. "
                            f"The next one can go out after {clock_time(free)}",
                            until=free,
                        )
            times.append(slot)
            self._write()
            return slot

    def _give_back(self, slot: float) -> None:
        """The action never went out, so it does not count."""
        with self._lock:
            self.sync()
            if slot in self.history.times:
                self.history.times.remove(slot)
                self._write()

    def _check_pause(self, cleanup: bool) -> None:
        self.sync()
        until = self.paused_until
        if until is not None and not cleanup:
            raise exceptions.ActionPaused(
                f"Actions are paused until {clock_time(until)}, because {self.history.paused_because}",
                until=until,
                reason=self.history.paused_because,
            )

    # --- noticing warnings

    def saw_answer(self, path: str, params: dict[str, Any], data: Any) -> None:
        """Pause if TikTok's answer to an action shows that it was dropped or refused."""
        if isinstance(data, dict):
            self._warn(*_warning(path, params, data))

    def saw_error(self, exc: Exception) -> None:
        """Pause if an action failed because TikTok turned the account away."""
        if isinstance(exc, exceptions.AuthError):
            self._warn("TikTok turned the account away", True)
        elif isinstance(exc, exceptions.CaptchaRequired):
            self._warn("TikTok asked for a captcha", False)
        elif isinstance(exc, exceptions.RateLimited):
            self._warn("TikTok said there were too many requests", False)

    def _warn(self, reason: str, login: bool) -> None:
        # An old login can simply run out. One that ends within a day of other actions is a warning.
        if reason and not (login and self.count(DAY) < 2):
            self.pause(reason)

    # --- saving

    def sync(self) -> None:
        """Take in what other scripts saved for this account since we last looked."""
        if self._load is not None:
            with contextlib.suppress(Exception):
                self.merge(self._load())

    def merge(self, other: ActionHistory | None) -> None:
        if other is None:
            return
        with self._lock:
            mine = self.history
            mine.times = sorted({*mine.times, *other.times})
            if other.pause_changed > mine.pause_changed:
                mine.paused_until, mine.paused_because = other.paused_until, other.paused_because
                mine.pause_changed = other.pause_changed

    def _write(self) -> None:
        if self._save is not None:
            with contextlib.suppress(OSError):  # a read-only settings file must not stop the action
                self._save()


def saved_history(settings: ClientSettings | None, cookies: dict[str, str]) -> ActionHistory | None:
    """The history in `settings`, unless it belongs to another account."""
    if settings is None:
        return None
    theirs, ours = account_id(settings.cookies), account_id(cookies)
    return None if theirs and ours and theirs != ours else settings.actions


def pacer_of(http: Any) -> ActionPacer | None:
    pacer = getattr(http, "actions", None)
    return pacer if isinstance(pacer, ActionPacer) else None


def clock_time(when: datetime) -> str:
    """A time of day, with the date when it isn't today."""
    return f"{when:%H:%M}" if when.date() == datetime.now().date() else f"{when:%H:%M on} {when.day} {when:%B}"


def _about_the_target(code: int) -> bool:
    """Codes TikTok's website uses for a wrong request, or a post or person that is gone or private."""
    return code == 5 or 10200 <= code < 10300 or 200000 <= code < 210000


def _warning(path: str, params: dict[str, Any], data: dict[str, Any]) -> tuple[str, bool]:
    """Why an answer is a warning ("" when it isn't), and whether it means the login has ended."""
    result = ActionResult.from_raw(data)
    if result.status_code in (8, 10102):
        return "TikTok ended the login", True
    if not result.ok:
        if _about_the_target(result.status_code):
            return "", False
        return f"TikTok refused the last action (code {result.status_code})", False
    if path.endswith("/commit/item/digg/") and data.get("is_digg") == params.get("type"):
        return "TikTok ignored the last like", False
    if path.endswith("/comment/publish/") and (data.get("comment") or {}).get("status", 1) != 1:
        return "TikTok hid the last comment", False
    return "", False
