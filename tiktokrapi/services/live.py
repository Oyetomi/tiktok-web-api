"""Synchronous and asynchronous TikTok LIVE / Webcast services."""
from __future__ import annotations

import asyncio
import builtins
import contextlib
import time
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from typing import Any
from urllib.parse import urlencode

from .. import config, exceptions
from ..async_http import AsyncHttpClient
from ..endpoints import interact as ep_interact
from ..endpoints import live as ep_live
from ..http import HttpClient
from ..pagination import async_paginate, paginate
from ..settings import DeviceProfile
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
from ._common import async_exec_spec, exec_spec, resolve_device, resolve_ua, room_key


class LiveService:
    """TikTok LIVE room info, batch checks, gifts, search, polling, and WebSocket streaming."""

    def __init__(
        self,
        http: HttpClient,
        *,
        get_device_id: Callable[[], str] | None = None,
        get_device: Callable[[], DeviceProfile | None] | None = None,
        get_ua: Callable[[], str | None] | None = None,
    ):
        self.http = http
        self._get_device_id = get_device_id
        self._get_device = get_device
        self._get_ua = get_ua

    def _device_id(self) -> str:
        if self._get_device_id is not None:
            return self._get_device_id()
        return self.http.device_id or ""

    def _webcast_get_json(self, url: str, *, label: str) -> dict[str, Any]:
        r = self.http.raw_request(
            "GET",
            url,
            headers={"User-Agent": resolve_ua(self.http, self._get_ua), "Referer": f"{config.API_BASE}/live"},
            timeout=config.DEFAULT_TIMEOUT,
            ingest_cookies=False,
        )
        if r.status_code != 200 or not r.text.startswith("{"):
            raise exceptions.InvalidResponse(
                f"{label} failed (status {r.status_code}): {r.text[:200]}"
            )
        parsed = r.json()
        return parsed if isinstance(parsed, dict) else {}

    def user_room(self, unique_id: str, *, source_type: int = 54) -> LiveRoom:
        data = exec_spec(
            self.http, ep_live.build_live_user_room(unique_id, source_type=source_type)
        )
        return ep_live.parse_live_user_room(data, unique_id=unique_id)

    def is_live(self, unique_id: str) -> bool:
        return self.user_room(unique_id).is_live

    def room_info(self, room_id: str) -> LiveRoom:
        data = self._webcast_get_json(
            ep_live.webcast_room_info_url(room_id), label="webcast room info"
        )
        return ep_live.parse_webcast_room_info(data, room_id=room_id)

    def rooms_info(self, room_ids: str | Iterable[str]) -> dict[str, LiveRoom]:
        data = self._webcast_get_json(
            ep_live.webcast_mget_room_info_url(room_ids), label="webcast mget_info"
        )
        return ep_live.parse_webcast_mget_room_info(data)

    def check_alive(self, room_ids: str | Iterable[str]) -> dict[str, bool]:
        data = self._webcast_get_json(
            ep_live.webcast_check_alive_url(room_ids), label="webcast check_alive"
        )
        return ep_live.parse_webcast_check_alive(data)

    def gift_list(self, room_id: str) -> builtins.list[LiveGift]:
        data = self._webcast_get_json(
            ep_live.webcast_gift_list_url(room_id), label="webcast gift list"
        )
        return ep_live.parse_webcast_gift_list(data)

    def resolve_room_id(self, room_id_or_username: str) -> str:
        s = str(room_id_or_username).strip()
        if s.isdigit():
            return s
        room = self.user_room(s)
        if not room.room_id:
            raise exceptions.NotFound(f"No active LIVE room found for {room_id_or_username!r}")
        return room.room_id

    def poll_messages(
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
        rid = self.resolve_room_id(room_id)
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
            device_id=self._device_id(),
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
                "User-Agent": resolve_ua(self.http, self._get_ua),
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

    def iter_events(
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
        rid = self.resolve_room_id(room_id)
        cur = cursor
        ext = internal_ext
        seen_ids: set[int] = set()
        for poll_idx in range(max_polls):
            batch = self.poll_messages(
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

    def stream_events(
        self,
        room_id_or_username: str,
        *,
        max_events: int = 0,
        duration_s: float = 0.0,
        include_initial: bool = True,
        recv_timeout: float = 5.0,
        fallback_to_poll: bool = True,
    ) -> Iterator[LiveEvent]:
        rid = self.resolve_room_id(room_id_or_username)
        deadline = (time.monotonic() + duration_s) if duration_s > 0 else None
        yielded = 0
        seen_ids: set[int] = set()

        initial = self.poll_messages(rid)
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
            for ev in self.iter_events(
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

        dev = resolve_device(self.http, self._get_device)
        ua = resolve_ua(self.http, self._get_ua)
        ws_url = ep_live.webcast_ws_url(
            push_server=initial.push_server,
            room_id=rid,
            cursor=initial.cursor,
            internal_ext=initial.internal_ext,
            route_params=initial.route_params,
            heartbeat_duration=initial.heartbeat_duration,
            ua=ua,
            app_language=getattr(dev, "app_language", "en"),
            browser_language=getattr(dev, "browser_language", "en-US"),
            browser_platform=getattr(dev, "browser_platform", "MacIntel"),
            tz_name=getattr(dev, "tz_name", "UTC"),
            screen_width=getattr(dev, "screen_width", 1440),
            screen_height=getattr(dev, "screen_height", 900),
        )
        hb_interval = max((initial.heartbeat_duration or 10000) / 1000.0, 5.0)
        last_hb = time.monotonic()
        ws = self.http.ws_connect(
            ws_url,
            headers={"User-Agent": ua, "Origin": config.API_BASE},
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

    def send_chat(
        self,
        room_id: str,
        content: str,
        *,
        check: bool = False,
    ) -> dict[str, Any]:
        payload = ep_live.build_webcast_chat_payload(room_id, content)
        r = self.http.raw_request(
            "POST",
            ep_live.webcast_chat_send_url(),
            data=urlencode(payload),
            headers={
                "User-Agent": resolve_ua(self.http, self._get_ua),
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
        parsed = r.json()
        out = parsed if isinstance(parsed, dict) else {}
        if check:
            ep_interact.check_action_response(out, action="live_send_chat")
        return out

    def search(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[builtins.list[LiveRoom], int, bool]:
        data = exec_spec(self.http, ep_live.build_search_live(keyword, cursor=cursor, count=count))
        return ep_live.parse_search_live_page(data)

    def iter_search(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> Iterator[LiveRoom]:
        return paginate(
            lambda cur: self.search(keyword, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=room_key,
        )


class AsyncLiveService:
    """Native async TikTok LIVE room info, batch checks, gifts, search, and WebSocket streaming."""

    def __init__(
        self,
        http: AsyncHttpClient,
        *,
        get_device_id: Callable[[], str] | None = None,
        get_device: Callable[[], DeviceProfile | None] | None = None,
        get_ua: Callable[[], str | None] | None = None,
    ):
        self.http = http
        self._get_device_id = get_device_id
        self._get_device = get_device
        self._get_ua = get_ua

    def _device_id(self) -> str:
        if self._get_device_id is not None:
            return self._get_device_id()
        return self.http.device_id or ""

    async def _webcast_get_json(self, url: str, *, label: str) -> dict[str, Any]:
        r = await self.http.raw_request(
            "GET",
            url,
            headers={"User-Agent": resolve_ua(self.http, self._get_ua), "Referer": f"{config.API_BASE}/live"},
            timeout=config.DEFAULT_TIMEOUT,
            ingest_cookies=False,
        )
        if r.status_code != 200 or not r.text.startswith("{"):
            raise exceptions.InvalidResponse(
                f"{label} failed (status {r.status_code}): {r.text[:200]}"
            )
        parsed = r.json()
        return parsed if isinstance(parsed, dict) else {}

    async def user_room(self, unique_id: str, *, source_type: int = 54) -> LiveRoom:
        data = await async_exec_spec(
            self.http, ep_live.build_live_user_room(unique_id, source_type=source_type)
        )
        return ep_live.parse_live_user_room(data, unique_id=unique_id)

    async def is_live(self, unique_id: str) -> bool:
        return (await self.user_room(unique_id)).is_live

    async def room_info(self, room_id: str) -> LiveRoom:
        data = await self._webcast_get_json(
            ep_live.webcast_room_info_url(room_id), label="webcast room info"
        )
        return ep_live.parse_webcast_room_info(data, room_id=room_id)

    async def rooms_info(self, room_ids: str | Iterable[str]) -> dict[str, LiveRoom]:
        data = await self._webcast_get_json(
            ep_live.webcast_mget_room_info_url(room_ids), label="webcast mget_info"
        )
        return ep_live.parse_webcast_mget_room_info(data)

    async def check_alive(self, room_ids: str | Iterable[str]) -> dict[str, bool]:
        data = await self._webcast_get_json(
            ep_live.webcast_check_alive_url(room_ids), label="webcast check_alive"
        )
        return ep_live.parse_webcast_check_alive(data)

    async def gift_list(self, room_id: str) -> builtins.list[LiveGift]:
        data = await self._webcast_get_json(
            ep_live.webcast_gift_list_url(room_id), label="webcast gift list"
        )
        return ep_live.parse_webcast_gift_list(data)

    async def resolve_room_id(self, room_id_or_username: str) -> str:
        s = str(room_id_or_username).strip()
        if s.isdigit():
            return s
        room = await self.user_room(s)
        if not room.room_id:
            raise exceptions.NotFound(f"No active LIVE room found for {room_id_or_username!r}")
        return room.room_id

    async def poll_messages(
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
        rid = await self.resolve_room_id(room_id)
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
            device_id=self._device_id(),
            user_id=user_id,
            history_comment_count=history_comment_count,
            base_params=base_params,
            extra_params=extra_params,
        )
        if sign and hasattr(self.http, "signer") and self.http.signer is not None:
            asign = getattr(self.http.signer, "asign", None)
            if callable(asign):
                url = str(await asign(url))
            else:
                url = await asyncio.to_thread(self.http.signer.sign, url)
        r = await self.http.raw_request(
            "GET",
            url,
            headers={
                "User-Agent": resolve_ua(self.http, self._get_ua),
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

    async def iter_events(
        self,
        room_id: str,
        *,
        max_polls: int = 10,
        poll_interval: float | None = None,
        cursor: str = "",
        internal_ext: str = "",
        fetch_rule: int = 1,
        user_id: str = "",
    ) -> AsyncIterator[LiveEvent]:
        rid = await self.resolve_room_id(room_id)
        cur = cursor
        ext = internal_ext
        seen_ids: set[int] = set()
        for poll_idx in range(max_polls):
            batch = await self.poll_messages(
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
                    await asyncio.sleep(wait_s)

    async def stream_events(
        self,
        room_id_or_username: str,
        *,
        max_events: int = 0,
        duration_s: float = 0.0,
        include_initial: bool = True,
        recv_timeout: float = 5.0,
        fallback_to_poll: bool = True,
    ) -> AsyncIterator[LiveEvent]:
        rid = await self.resolve_room_id(room_id_or_username)
        deadline = (time.monotonic() + duration_s) if duration_s > 0 else None
        yielded = 0
        seen_ids: set[int] = set()

        initial = await self.poll_messages(rid)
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
            async for ev in self.iter_events(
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

        dev = resolve_device(self.http, self._get_device)
        ua = resolve_ua(self.http, self._get_ua)
        ws_url = ep_live.webcast_ws_url(
            push_server=initial.push_server,
            room_id=rid,
            cursor=initial.cursor,
            internal_ext=initial.internal_ext,
            route_params=initial.route_params,
            heartbeat_duration=initial.heartbeat_duration,
            ua=ua,
            app_language=getattr(dev, "app_language", "en"),
            browser_language=getattr(dev, "browser_language", "en-US"),
            browser_platform=getattr(dev, "browser_platform", "MacIntel"),
            tz_name=getattr(dev, "tz_name", "UTC"),
            screen_width=getattr(dev, "screen_width", 1440),
            screen_height=getattr(dev, "screen_height", 900),
        )
        hb_interval = max((initial.heartbeat_duration or 10000) / 1000.0, 5.0)
        last_hb = time.monotonic()
        async with self.http.ws_connect(
            ws_url,
            headers={"User-Agent": ua, "Origin": config.API_BASE},
            timeout=config.DEFAULT_TIMEOUT,
        ) as ws:
            while True:
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    return
                if now - last_hb >= hb_interval:
                    with contextlib.suppress(Exception):
                        await ws.send_binary(encode_heartbeat_frame())
                    last_hb = now
                wait_t = recv_timeout
                if deadline is not None:
                    wait_t = min(wait_t, max(0.1, deadline - now))
                try:
                    raw_data, _flags = await asyncio.wait_for(ws.recv(), timeout=wait_t)
                except (TimeoutError, asyncio.TimeoutError):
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
                        await ws.send_binary(encode_ack_frame(frame.log_id, parsed.internal_ext))
                for ev in parsed.events:
                    if ev.msg_id and ev.msg_id in seen_ids:
                        continue
                    if ev.msg_id:
                        seen_ids.add(ev.msg_id)
                    yield ev
                    yielded += 1
                    if max_events > 0 and yielded >= max_events:
                        return

    async def send_chat(
        self,
        room_id: str,
        content: str,
        *,
        check: bool = False,
    ) -> dict[str, Any]:
        payload = ep_live.build_webcast_chat_payload(room_id, content)
        r = await self.http.raw_request(
            "POST",
            ep_live.webcast_chat_send_url(),
            data=urlencode(payload),
            headers={
                "User-Agent": resolve_ua(self.http, self._get_ua),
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
        parsed = r.json()
        out = parsed if isinstance(parsed, dict) else {}
        if check:
            ep_interact.check_action_response(out, action="live_send_chat")
        return out

    async def search(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[builtins.list[LiveRoom], int, bool]:
        data = await async_exec_spec(
            self.http, ep_live.build_search_live(keyword, cursor=cursor, count=count)
        )
        return ep_live.parse_search_live_page(data)

    async def iter_search(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> AsyncIterator[LiveRoom]:
        async for r in async_paginate(
            lambda cur: self.search(keyword, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=room_key,
        ):
            yield r
