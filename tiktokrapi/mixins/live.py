"""TikTok LIVE / Webcast Client mixin delegating to `ServiceRegistry.live`.

Live-verified (2026-12-29):
  - `live_user_room`, `is_user_live`, `live_room_info`, `live_rooms_info`,
    `live_check_alive`, `live_gift_list`, `search_live`, `iter_search_live`,
    `live_poll_messages` (signed `/webcast/im/fetch/`), `iter_live_events`,
    `stream_live_events` (WebSocket `PushFrame` + automatic ACK/heartbeat).

APK-verified (`tiktok-48-4-2.apk`, `classes32.dex`):
  - `live_send_chat`.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import Any

from .._live_engine import LiveReconnect
from ..live import LiveListener
from ..types import LiveGift, LiveRoom
from ..webcast_proto import LiveEvent, WebcastFetchResult
from ._base import _ClientMixinBase


class LiveMixin(_ClientMixinBase):
    def _resolve_live_room_id(self, room_id_or_username: str) -> str:
        return self._services().live.resolve_room_id(room_id_or_username)

    def _webcast_get_json(self, url: str, *, label: str) -> dict[str, Any]:
        return self._services().live._webcast_get_json(url, label=label)

    def live_user_room(self, unique_id: str, *, source_type: int = 54) -> LiveRoom:
        """Fetch LIVE room snapshot for a TikTok `@username` via `/api-live/user/room/`."""
        return self._services().live.user_room(unique_id, source_type=source_type)

    def is_user_live(self, unique_id: str) -> bool:
        """Return True if `@username` is currently broadcasting LIVE (`status == 2`)."""
        return self._services().live.is_live(unique_id)

    def live_room_info(self, room_id: str) -> LiveRoom:
        """Fetch detailed LIVE room metadata + HLS/FLV stream URLs via `webcast/room/info/`."""
        return self._services().live.room_info(room_id)

    def live_rooms_info(self, room_ids: str | Iterable[str]) -> dict[str, LiveRoom]:
        """Batch-fetch LIVE room metadata via `webcast/room/mget_info/` (live-verified)."""
        return self._services().live.rooms_info(room_ids)

    def live_check_alive(self, room_ids: str | Iterable[str]) -> dict[str, bool]:
        """Batch-check whether LIVE room IDs are active via `webcast/room/check_alive/` (live-verified)."""
        return self._services().live.check_alive(room_ids)

    def live_gift_list(self, room_id: str) -> list[LiveGift]:
        """Fetch the LIVE room gift catalog via `webcast/gift/list/` (live-verified)."""
        return self._services().live.gift_list(room_id)

    def live_poll_messages(
        self,
        room_id: str,
        *,
        cursor: str = "",
        internal_ext: str = "",
        fetch_rule: int = 1,
        last_rtt: int = 0,
        user_id: str = "",
        history_comment_count: int = 6,
        sign: bool = True,
        extra_params: dict[str, Any] | None = None,
    ) -> WebcastFetchResult:
        """Poll LIVE room protobuf events via signed `/webcast/im/fetch/` (live-verified 2026-12-29)."""
        return self._services().live.poll_messages(
            room_id,
            cursor=cursor,
            internal_ext=internal_ext,
            fetch_rule=fetch_rule,
            last_rtt=last_rtt,
            user_id=user_id,
            history_comment_count=history_comment_count,
            sign=sign,
            extra_params=extra_params,
        )

    def iter_live_events(
        self,
        room_id: str,
        *,
        max_polls: int = 10,
        poll_interval: float | None = None,
        cursor: str = "",
        internal_ext: str = "",
        fetch_rule: int = 1,
        user_id: str = "",
    ) -> Iterator[LiveEvent]:
        """Poll signed `/webcast/im/fetch/` sequentially and yield decoded `LiveEvent` items."""
        return self._services().live.iter_events(
            room_id,
            max_polls=max_polls,
            poll_interval=poll_interval,
            cursor=cursor,
            internal_ext=internal_ext,
            fetch_rule=fetch_rule,
            user_id=user_id,
        )

    def stream_live_events(
        self,
        room_id_or_username: str,
        *,
        max_events: int = 0,
        duration_s: float = 0.0,
        include_initial: bool = True,
        recv_timeout: float = 5.0,
        fallback_to_poll: bool = True,
        max_reconnects: int | None = 10,
        on_reconnect: Callable[[LiveReconnect], Any] | None = None,
        stop: Callable[[], bool] | None = None,
    ) -> Iterator[LiveEvent]:
        """Stream LIVE chat, gifts, likes, joins, follows, and viewer counts as they happen.

        When the connection drops it is reopened, and TikTok sends what was missed. The stream
        gives up with `LiveDisconnected` after `max_reconnects` failed attempts in a row (0 never
        reconnects, `None` never gives up). `on_reconnect` is called before each attempt.

        When the LIVE ends, the last event has `event.ended` set. The stream also finishes after
        `max_events`, after `duration_s`, or soon after `stop()` returns True. Raises `NotLive`
        if there is no LIVE to follow.
        """
        return self._services().live.stream_events(
            room_id_or_username,
            max_events=max_events,
            duration_s=duration_s,
            include_initial=include_initial,
            recv_timeout=recv_timeout,
            fallback_to_poll=fallback_to_poll,
            max_reconnects=max_reconnects,
            on_reconnect=on_reconnect,
            stop=stop,
        )

    def live_listener(self, room_id_or_username: str, **options: Any) -> LiveListener:
        """Handle LIVE events with functions: register them with `.on(...)`, then call `.run()`.

        Takes the same options as `stream_live_events`, except `on_reconnect` and `stop`.
        """
        return LiveListener(self, room_id_or_username, **options)

    def live_send_chat(
        self,
        room_id: str,
        content: str,
        *,
        check: bool = False,
    ) -> dict[str, Any]:
        """Send a chat comment to a LIVE room via `POST /webcast/room/chat/` (APK-verified)."""
        return self._services().live.send_chat(room_id, content, check=check)

    def search_live(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[LiveRoom], int, bool]:
        """Search currently broadcasting LIVE streams via `/api/search/live/full/`."""
        return self._services().live.search(keyword, cursor=cursor, count=count)

    def iter_search_live(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> Iterator[LiveRoom]:
        """Auto-paginating iterator over LIVE streams matching `keyword`."""
        return self._services().live.iter_search(
            keyword, amount=amount, page_size=page_size, max_pages=max_pages
        )
