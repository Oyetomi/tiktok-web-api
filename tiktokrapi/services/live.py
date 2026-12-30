"""Synchronous and asynchronous TikTok LIVE / Webcast services."""
from __future__ import annotations

import asyncio
import builtins
import contextlib
import inspect
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterable, Iterator
from contextlib import aclosing
from typing import Any
from urllib.parse import urlencode

from .. import config, exceptions
from .._live_engine import (
    DROPS,
    RECV_ERRORS,
    ConnectionDropped,
    LiveReconnect,
    StreamState,
    end_event,
    socket_url,
)
from ..async_http import AsyncHttpClient
from ..endpoints import interact as ep_interact
from ..endpoints import live as ep_live
from ..http import HttpClient
from ..pacing import pacer_of
from ..pagination import async_paginate, paginate
from ..settings import DeviceProfile
from ..types import LiveGift, LiveRoom
from ..webcast_proto import (
    LiveEvent,
    WebcastFetchResult,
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

    def _open_room(self, room_id_or_username: str) -> str:
        """Resolve a stream target to a room ID, or raise `NotLive`."""
        target = str(room_id_or_username).strip()
        room_id = target
        if not target.isdigit():
            room = self.user_room(target)
            if room.room_id and room.is_live:
                return room.room_id
            room_id = room.room_id
        if not room_id or self._is_over(room_id):  # a paused LIVE is not over
            raise exceptions.NotLive(f"{target} is not LIVE right now")
        return room_id

    def _is_over(self, room_id: str) -> bool:
        """Whether TikTok says the room has ended. A failed check is not an answer, so it is False."""
        try:
            return self.check_alive(room_id).get(room_id) is False
        except DROPS:
            return False

    def stream_events(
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
        room_id = self._open_room(room_id_or_username)
        state = StreamState(
            max_events=max_events,
            duration_s=duration_s,
            max_reconnects=max_reconnects,
            stop=stop,
            closed=lambda: bool(getattr(self.http, "closed", False)),
        )
        first = self.poll_messages(room_id)
        if include_initial:
            yield from state.fresh(first.events)
        else:
            state.skip(first.events)
        state.move_to(first)
        handshake: WebcastFetchResult | None = first
        while not state.finished():
            try:
                if handshake is None:
                    handshake = self.poll_messages(room_id)
                if handshake.push_server:
                    yield from self._read_socket(room_id, state, handshake, recv_timeout)
                elif fallback_to_poll:
                    yield from self._read_polls(room_id, state, handshake)
                else:
                    raise ConnectionDropped("TikTok did not offer a streaming server")
                continue
            except DROPS as exc:
                error = exc
            if state.finished():
                return
            if self._is_over(room_id):
                yield from state.fresh([end_event(room_id)])
                return
            handshake = None
            retry = state.next_try(error)
            if on_reconnect is not None:
                on_reconnect(retry)
            for nap in state.naps(retry.delay):
                time.sleep(nap)

    def _read_socket(
        self, room_id: str, state: StreamState, handshake: WebcastFetchResult, recv_timeout: float
    ) -> Iterator[LiveEvent]:
        """Yield events from one WebSocket until the stream finishes or the connection drops."""
        ua = resolve_ua(self.http, self._get_ua)
        device = resolve_device(self.http, self._get_device)
        ws = self.http.ws_connect(
            socket_url(handshake, state, room_id, device=device, ua=ua, tz_name=self.http.time_zone),
            headers={"User-Agent": ua, "Origin": config.API_BASE},
            timeout=config.DEFAULT_TIMEOUT,
        )
        try:
            state.connected(handshake.heartbeat_duration)
            while not state.finished():
                if state.heartbeat_due():
                    ws.send_binary(encode_heartbeat_frame())
                message = None
                try:
                    raw, flags = ws.recv(timeout=state.wait(recv_timeout))
                except RECV_ERRORS as exc:
                    state.check_timeout(exc)
                else:
                    message = state.read(bytes(raw), flags)
                if message is not None:
                    if message.batch.need_ack:
                        ws.send_binary(encode_ack_frame(message.log_id, message.batch.internal_ext))
                    yield from state.fresh(message.batch.events)
                    state.move_to(message.batch)
                if state.should_check_room() and self._is_over(room_id):
                    yield from state.fresh([end_event(room_id)])
        finally:
            with contextlib.suppress(Exception):
                ws.close()

    def _read_polls(
        self, room_id: str, state: StreamState, batch: WebcastFetchResult
    ) -> Iterator[LiveEvent]:
        """Yield events by asking repeatedly, for when TikTok offers no WebSocket."""
        state.connected(0)
        while not state.finished():
            for nap in state.naps(max(batch.fetch_interval / 1000.0, 1.0)):
                time.sleep(nap)
            if state.finished():
                return
            batch = self.poll_messages(
                room_id, cursor=state.cursor, internal_ext=state.internal_ext
            )
            state.polled(batch)
            yield from state.fresh(batch.events)
            state.move_to(batch)
            if state.should_check_room() and self._is_over(room_id):
                yield from state.fresh([end_event(room_id)])

    def send_chat(
        self,
        room_id: str,
        content: str,
        *,
        check: bool = False,
    ) -> dict[str, Any]:
        payload = ep_live.build_webcast_chat_payload(room_id, content)
        pacer = pacer_of(self.http)
        if pacer is not None:
            pacer.wait()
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
            turned_away = exceptions.AuthError(f"webcast chat rejected (status {r.status_code})")
            if pacer is not None:
                pacer.saw_error(turned_away)
            raise turned_away
        if r.status_code != 200 or not r.text.startswith("{"):
            raise exceptions.InvalidResponse(
                f"webcast chat failed (status {r.status_code}): {r.text[:200]}"
            )
        parsed = r.json()
        out = parsed if isinstance(parsed, dict) else {}
        if pacer is not None:
            pacer.saw_answer(ep_live.webcast_chat_send_url(), {}, out)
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

    async def _open_room(self, room_id_or_username: str) -> str:
        """Resolve a stream target to a room ID, or raise `NotLive`."""
        target = str(room_id_or_username).strip()
        room_id = target
        if not target.isdigit():
            room = await self.user_room(target)
            if room.room_id and room.is_live:
                return room.room_id
            room_id = room.room_id
        if not room_id or await self._is_over(room_id):  # a paused LIVE is not over
            raise exceptions.NotLive(f"{target} is not LIVE right now")
        return room_id

    async def _is_over(self, room_id: str) -> bool:
        """Whether TikTok says the room has ended. A failed check is not an answer, so it is False."""
        try:
            return (await self.check_alive(room_id)).get(room_id) is False
        except DROPS:
            return False

    async def stream_events(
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
    ) -> AsyncIterator[LiveEvent]:
        room_id = await self._open_room(room_id_or_username)
        state = StreamState(
            max_events=max_events,
            duration_s=duration_s,
            max_reconnects=max_reconnects,
            stop=stop,
            closed=lambda: bool(getattr(self.http, "closed", False)),
        )
        first = await self.poll_messages(room_id)
        if include_initial:
            for event in state.fresh(first.events):
                yield event
        else:
            state.skip(first.events)
        state.move_to(first)
        handshake: WebcastFetchResult | None = first
        while not state.finished():
            try:
                if handshake is None:
                    handshake = await self.poll_messages(room_id)
                if handshake.push_server:
                    source = self._read_socket(room_id, state, handshake, recv_timeout)
                    async with aclosing(source) as events:
                        async for event in events:
                            yield event
                elif fallback_to_poll:
                    async with aclosing(self._read_polls(room_id, state, handshake)) as events:
                        async for event in events:
                            yield event
                else:
                    raise ConnectionDropped("TikTok did not offer a streaming server")
                continue
            except DROPS as exc:
                error = exc
            if state.finished():
                return
            if await self._is_over(room_id):
                for event in state.fresh([end_event(room_id)]):
                    yield event
                return
            handshake = None
            retry = state.next_try(error)
            if on_reconnect is not None:
                result = on_reconnect(retry)
                if inspect.isawaitable(result):
                    await result
            for nap in state.naps(retry.delay):
                await asyncio.sleep(nap)

    async def _read_socket(
        self, room_id: str, state: StreamState, handshake: WebcastFetchResult, recv_timeout: float
    ) -> AsyncGenerator[LiveEvent, None]:
        """Yield events from one WebSocket until the stream finishes or the connection drops."""
        ua = resolve_ua(self.http, self._get_ua)
        device = resolve_device(self.http, self._get_device)
        async with self.http.ws_connect(
            socket_url(handshake, state, room_id, device=device, ua=ua, tz_name=self.http.time_zone),
            headers={"User-Agent": ua, "Origin": config.API_BASE},
            timeout=config.DEFAULT_TIMEOUT,
        ) as ws:
            state.connected(handshake.heartbeat_duration)
            while not state.finished():
                if state.heartbeat_due():
                    await ws.send_binary(encode_heartbeat_frame())
                message = None
                try:
                    raw, flags = await ws.recv(timeout=state.wait(recv_timeout))
                except RECV_ERRORS as exc:
                    state.check_timeout(exc)
                else:
                    message = state.read(bytes(raw), flags)
                if message is not None:
                    if message.batch.need_ack:
                        await ws.send_binary(encode_ack_frame(message.log_id, message.batch.internal_ext))
                    for event in state.fresh(message.batch.events):
                        yield event
                    state.move_to(message.batch)
                if state.should_check_room() and await self._is_over(room_id):
                    for event in state.fresh([end_event(room_id)]):
                        yield event

    async def _read_polls(
        self, room_id: str, state: StreamState, batch: WebcastFetchResult
    ) -> AsyncGenerator[LiveEvent, None]:
        """Yield events by asking repeatedly, for when TikTok offers no WebSocket."""
        state.connected(0)
        while not state.finished():
            for nap in state.naps(max(batch.fetch_interval / 1000.0, 1.0)):
                await asyncio.sleep(nap)
            if state.finished():
                return
            batch = await self.poll_messages(
                room_id, cursor=state.cursor, internal_ext=state.internal_ext
            )
            state.polled(batch)
            for event in state.fresh(batch.events):
                yield event
            state.move_to(batch)
            if state.should_check_room() and await self._is_over(room_id):
                for event in state.fresh([end_event(room_id)]):
                    yield event

    async def send_chat(
        self,
        room_id: str,
        content: str,
        *,
        check: bool = False,
    ) -> dict[str, Any]:
        payload = ep_live.build_webcast_chat_payload(room_id, content)
        pacer = pacer_of(self.http)
        if pacer is not None:
            await pacer.wait_async()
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
            turned_away = exceptions.AuthError(f"webcast chat rejected (status {r.status_code})")
            if pacer is not None:
                pacer.saw_error(turned_away)
            raise turned_away
        if r.status_code != 200 or not r.text.startswith("{"):
            raise exceptions.InvalidResponse(
                f"webcast chat failed (status {r.status_code}): {r.text[:200]}"
            )
        parsed = r.json()
        out = parsed if isinstance(parsed, dict) else {}
        if pacer is not None:
            pacer.saw_answer(ep_live.webcast_chat_send_url(), {}, out)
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
