"""TikTok LIVE / Webcast mixin.

Live-verified (2026-12-29):
  - `live_user_room`, `is_user_live`, `live_room_info`, `live_rooms_info`,
    `live_check_alive`, `live_gift_list`, `search_live`, `iter_search_live`,
    `live_poll_messages` (signed `/webcast/im/fetch/`), `iter_live_events`,
    `stream_live_events` (WebSocket `PushFrame` + automatic ACK/heartbeat).

APK-verified (`tiktok-48-4-2.apk`, `classes32.dex`):
  - `live_send_chat`.
"""
from __future__ import annotations

import contextlib
import time
from collections.abc import Iterable, Iterator
from typing import Any
from urllib.parse import urlencode

from .. import config, exceptions
from ..endpoints import interact as ep_interact
from ..endpoints import live as ep_live
from ..pagination import paginate
from ..types import LiveGift, LiveRoom
from ..webcast_proto import (
    LiveEvent,
    WebcastFetchResult,
    decode_push_frame,
    decode_push_frame_payload,
    decode_webcast_fetch_result,
    encode_ack_frame,
    encode_heartbeat_frame,
)
from ._base import _ClientMixinBase, exec_spec


def _room_key(item: Any) -> Any:
    return getattr(item, "room_id", item)


class LiveMixin(_ClientMixinBase):
    def _resolve_live_room_id(self, room_id_or_username: str) -> str:
        s = str(room_id_or_username).strip()
        if s.isdigit():
            return s
        room = self.live_user_room(s)
        if not room.room_id:
            raise exceptions.NotFound(f"No active LIVE room found for {room_id_or_username!r}")
        return room.room_id

    def _webcast_get_json(self, url: str, *, label: str) -> dict[str, Any]:
        r = self.http.raw_request(
            "GET",
            url,
            headers={"User-Agent": self.ua, "Referer": f"{config.API_BASE}/live"},
            timeout=config.DEFAULT_TIMEOUT,
            ingest_cookies=False,
        )
        if r.status_code != 200 or not r.text.startswith("{"):
            raise exceptions.InvalidResponse(
                f"{label} failed (status {r.status_code}): {r.text[:200]}"
            )
        parsed = r.json()
        return parsed if isinstance(parsed, dict) else {}

    def live_user_room(self, unique_id: str, *, source_type: int = 54) -> LiveRoom:
        """Fetch LIVE room snapshot for a TikTok `@username` via `/api-live/user/room/`."""
        data = exec_spec(
            self.http, ep_live.build_live_user_room(unique_id, source_type=source_type)
        )
        return ep_live.parse_live_user_room(data, unique_id=unique_id)

    def is_user_live(self, unique_id: str) -> bool:
        """Return True if `@username` is currently broadcasting LIVE (`status == 2`)."""
        return self.live_user_room(unique_id).is_live

    def live_room_info(self, room_id: str) -> LiveRoom:
        """Fetch detailed LIVE room metadata + HLS/FLV stream URLs via `webcast/room/info/`."""
        data = self._webcast_get_json(
            ep_live.webcast_room_info_url(room_id), label="webcast room info"
        )
        return ep_live.parse_webcast_room_info(data, room_id=room_id)

    def live_rooms_info(self, room_ids: str | Iterable[str]) -> dict[str, LiveRoom]:
        """Batch-fetch LIVE room metadata via `webcast/room/mget_info/` (live-verified)."""
        data = self._webcast_get_json(
            ep_live.webcast_mget_room_info_url(room_ids), label="webcast mget_info"
        )
        return ep_live.parse_webcast_mget_room_info(data)

    def live_check_alive(self, room_ids: str | Iterable[str]) -> dict[str, bool]:
        """Batch-check whether LIVE room IDs are active via `webcast/room/check_alive/` (live-verified)."""
        data = self._webcast_get_json(
            ep_live.webcast_check_alive_url(room_ids), label="webcast check_alive"
        )
        return ep_live.parse_webcast_check_alive(data)

    def live_gift_list(self, room_id: str) -> list[LiveGift]:
        """Fetch the LIVE room gift catalog via `webcast/gift/list/` (live-verified)."""
        data = self._webcast_get_json(
            ep_live.webcast_gift_list_url(room_id), label="webcast gift list"
        )
        return ep_live.parse_webcast_gift_list(data)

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
        rid = self._resolve_live_room_id(room_id)
        base_params = (
            self.http._base_params(from_page="live")
            if hasattr(self.http, "_base_params")
            else None
        )
        url = ep_live.webcast_im_fetch_url(
            rid,
            cursor=cursor,
            internal_ext=internal_ext,
            fetch_rule=fetch_rule,
            last_rtt=last_rtt,
            device_id=self.device_id,
            user_id=user_id,
            history_comment_count=history_comment_count,
            base_params=base_params,
            extra_params=extra_params,
        )
        if sign and hasattr(self.http, "signer") and self.http.signer is not None:
            url = self.http.signer.sign(url)
        r = self.http.raw_request(
            "GET",
            url,
            headers={
                "User-Agent": self.ua,
                "Referer": f"{config.API_BASE}/live",
                "Origin": config.API_BASE,
                "Accept": "*/*",
            },
            timeout=config.DEFAULT_TIMEOUT,
            ingest_cookies=True,
        )
        if r.status_code in (401, 403):
            raise exceptions.AuthError(f"webcast im/fetch rejected (status {r.status_code})")
        if r.status_code != 200:
            raise exceptions.InvalidResponse(
                f"webcast im/fetch failed (status {r.status_code})"
            )
        raw = bytes(r.content)
        if not raw:
            return WebcastFetchResult()
        if raw[:1] in (b"{", b"<"):
            raise exceptions.InvalidResponse(
                f"webcast im/fetch returned non-protobuf payload: {r.text[:160]}"
            )
        return decode_webcast_fetch_result(raw)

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
        rid = self._resolve_live_room_id(room_id)
        cur = cursor
        ext = internal_ext
        seen_ids: set[int] = set()
        for poll_idx in range(max_polls):
            batch = self.live_poll_messages(
                rid,
                cursor=cur,
                internal_ext=ext,
                fetch_rule=fetch_rule,
                user_id=user_id,
            )
            for ev in batch.events:
                if ev.msg_id and ev.msg_id in seen_ids:
                    continue
                if ev.msg_id:
                    seen_ids.add(ev.msg_id)
                yield ev
            if not batch.cursor and not batch.events:
                break
            cur = batch.cursor or cur
            ext = batch.internal_ext or ext
            if poll_idx + 1 < max_polls:
                wait_s = (
                    poll_interval
                    if poll_interval is not None
                    else max(batch.fetch_interval / 1000.0, 1.0)
                )
                if wait_s > 0:
                    time.sleep(wait_s)

    def stream_live_events(
        self,
        room_id_or_username: str,
        *,
        max_events: int = 0,
        duration_s: float = 0.0,
        include_initial: bool = True,
        recv_timeout: float = 5.0,
        fallback_to_poll: bool = True,
    ) -> Iterator[LiveEvent]:
        """Stream real-time LIVE chat/gifts/likes/viewers over WebSocket `PushFrame` (live-verified).

        Performs the signed `/webcast/im/fetch/` handshake to obtain `push_server`,
        `cursor`, and `route_params` (`wrss`), opens a binary WebSocket using this client's
        `curl_cffi` TLS session, decompresses gzipped `PushFrame` payloads, sends `ack`
        and periodic `hb` frames automatically, and falls back to HTTP polling if requested.
        """
        rid = self._resolve_live_room_id(room_id_or_username)
        deadline = (time.monotonic() + duration_s) if duration_s > 0 else None
        yielded = 0
        seen_ids: set[int] = set()

        initial = self.live_poll_messages(rid)
        if include_initial:
            for ev in initial.events:
                if ev.msg_id and ev.msg_id in seen_ids:
                    continue
                if ev.msg_id:
                    seen_ids.add(ev.msg_id)
                yield ev
                yielded += 1
                if max_events > 0 and yielded >= max_events:
                    return
                if deadline is not None and time.monotonic() >= deadline:
                    return

        if not initial.push_server:
            if not fallback_to_poll:
                return
            for ev in self.iter_live_events(
                rid, cursor=initial.cursor, internal_ext=initial.internal_ext
            ):
                if ev.msg_id and ev.msg_id in seen_ids:
                    continue
                if ev.msg_id:
                    seen_ids.add(ev.msg_id)
                yield ev
                yielded += 1
                if max_events > 0 and yielded >= max_events:
                    return
                if deadline is not None and time.monotonic() >= deadline:
                    return
            return

        ws_url = ep_live.webcast_ws_url(
            push_server=initial.push_server,
            room_id=rid,
            cursor=initial.cursor,
            internal_ext=initial.internal_ext,
            route_params=initial.route_params,
            heartbeat_duration=initial.heartbeat_duration,
            ua=self.ua,
            app_language=self.device.app_language,
            browser_language=self.device.browser_language,
            browser_platform=self.device.browser_platform,
            tz_name=self.device.tz_name,
            screen_width=self.device.screen_width,
            screen_height=self.device.screen_height,
        )
        hb_interval = max((initial.heartbeat_duration or 10000) / 1000.0, 5.0)
        last_hb = time.monotonic()
        ws = self.http.ws_connect(
            ws_url,
            headers={"User-Agent": self.ua, "Origin": config.API_BASE},
            timeout=config.DEFAULT_TIMEOUT,
        )
        try:
            while True:
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    return
                if now - last_hb >= hb_interval:
                    with contextlib.suppress(Exception):
                        ws.send_binary(encode_heartbeat_frame())
                    last_hb = now
                wait_t = recv_timeout
                if deadline is not None:
                    wait_t = min(wait_t, max(0.1, deadline - now))
                try:
                    raw_data, _flags = ws.recv(timeout=wait_t)
                except TimeoutError:
                    continue
                except Exception as exc:
                    if "timed out" in str(exc).lower() or "timeout" in str(exc).lower():
                        continue
                    break
                if not raw_data:
                    continue
                frame = decode_push_frame(bytes(raw_data))
                parsed = decode_push_frame_payload(frame)
                if parsed is None:
                    continue
                if parsed.need_ack:
                    with contextlib.suppress(Exception):
                        ws.send_binary(encode_ack_frame(frame.log_id, parsed.internal_ext))
                for ev in parsed.events:
                    if ev.msg_id and ev.msg_id in seen_ids:
                        continue
                    if ev.msg_id:
                        seen_ids.add(ev.msg_id)
                    yield ev
                    yielded += 1
                    if max_events > 0 and yielded >= max_events:
                        return
        finally:
            with contextlib.suppress(Exception):
                ws.close()

    def live_send_chat(
        self,
        room_id: str,
        content: str,
        *,
        check: bool = False,
    ) -> dict[str, Any]:
        """Send a chat comment to a LIVE room via `POST /webcast/room/chat/` (APK-verified)."""
        payload = ep_live.build_webcast_chat_payload(room_id, content)
        r = self.http.raw_request(
            "POST",
            ep_live.webcast_chat_send_url(),
            data=urlencode(payload),
            headers={
                "User-Agent": self.ua,
                "Referer": f"{config.API_BASE}/live",
                "Origin": config.API_BASE,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            timeout=config.DEFAULT_TIMEOUT,
            ingest_cookies=False,
        )
        if r.status_code in (401, 403):
            raise exceptions.AuthError(f"webcast chat rejected (status {r.status_code})")
        if r.status_code != 200 or not r.text.startswith("{"):
            raise exceptions.InvalidResponse(
                f"webcast chat failed (status {r.status_code}): {r.text[:200]}"
            )
        data = r.json()
        out = data if isinstance(data, dict) else {}
        if check:
            ep_interact.check_action_response(out, action="live_send_chat")
        return out

    def search_live(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[LiveRoom], int, bool]:
        """Search currently broadcasting LIVE streams via `/api/search/live/full/`."""
        data = exec_spec(
            self.http, ep_live.build_search_live(keyword, cursor=cursor, count=count)
        )
        return ep_live.parse_search_live_page(data)

    def iter_search_live(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> Iterator[LiveRoom]:
        """Auto-paginating iterator over LIVE streams matching `keyword`."""
        return paginate(
            lambda cur: self.search_live(keyword, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=_room_key,
        )
