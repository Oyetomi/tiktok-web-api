"""Synchronous and asynchronous Direct Messages (ByteDance IM protobuf) services."""
from __future__ import annotations

import asyncio
import builtins
import contextlib
import inspect
import secrets
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator
from contextlib import aclosing
from typing import Any

from .. import config, exceptions
from .._direct_engine import HEARTBEAT, HEARTBEAT_MS, INBOXES, DirectEvent, DirectStreamState
from .._live_engine import DROPS, RECV_ERRORS, LiveReconnect
from ..async_http import AsyncHttpClient
from ..endpoints import direct as ep_direct
from ..endpoints import users as ep_users
from ..http import HttpClient
from ..im_proto import (
    CONV_TYPE_ONE_TO_ONE,
    INPUT_SCENE_UNKNOWN,
    MSG_TYPE_PICTURE,
    MSG_TYPE_POST,
    REACTION_TYPE_EMOJI,
    SORT_ACTIVE_TIME,
    IMInboxPage,
    IMResponse,
    MediaUploadConfig,
    decode_response_envelope,
    encode_picture_content,
)
from ..pacing import pacer_of
from ..settings import DeviceProfile
from ..types import Video
from ._common import async_exec_spec, exec_spec, resolve_device_platform, resolve_ua


def _account_id(info: dict[str, Any]) -> int:
    data = info.get("data") or {}
    found = str(data.get("user_id_str") or data.get("user_id") or "")
    if not found.isdigit():
        raise exceptions.AuthError("Not logged in, or the session has expired")
    return int(found)


def _image_config(reply: IMResponse) -> MediaUploadConfig:
    found = next((c for c in reply.media_uploads if c.kind == 1 and c.host), None)
    if found is None:
        raise exceptions.UploadError(
            f"TikTok gave no place to store the picture: {reply.error_desc or reply.status_code}"
        )
    return found


def _inbox_page(reply: IMResponse, inbox_type: int) -> IMInboxPage | None:
    if reply.status_code:
        raise exceptions.InvalidResponse(
            f"inbox request failed: {reply.error_desc} (code {reply.status_code})"
        )
    return next((p for p in reply.inboxes if p.inbox_type == inbox_type), None)


def _start_time(reply: IMResponse) -> int:
    """TikTok's clock, so a wrong clock on this computer cannot skip messages."""
    return reply.server_time_ms or int(time.time() * 1000)


class DirectService:
    """Direct Messages (ByteDance IM protobuf + contact relations)."""

    def __init__(
        self,
        http: HttpClient,
        *,
        get_im_host: Callable[[], str] | None = None,
        get_device_id: Callable[[], str] | None = None,
        get_device: Callable[[], DeviceProfile | None] | None = None,
        get_ua: Callable[[], str | None] | None = None,
    ):
        self.http = http
        self._get_im_host = get_im_host
        self._get_device_id = get_device_id
        self._get_device = get_device
        self._get_ua = get_ua
        self._own: tuple[str, int] | None = None

    def _im_host(self, im_host: str | None) -> str:
        if im_host:
            return im_host
        if self._get_im_host is not None:
            return self._get_im_host()
        return "im-api-sg.tiktok.com"

    def _device_id(self) -> str:
        if self._get_device_id is not None:
            return self._get_device_id()
        return self.http.device_id or ""

    def _platform(self) -> str:
        return resolve_device_platform(self.http, self._get_device)

    def relations(
        self,
        *,
        count: int = 30,
        min_time: int = 0,
        max_time: int = 0,
        source: str = "share",
        with_fstatus: int = 1,
    ) -> dict[str, Any]:
        return exec_spec(
            self.http,
            ep_direct.build_direct_relations(
                count=count,
                min_time=min_time,
                max_time=max_time,
                source=source,
                with_fstatus=with_fstatus,
            ),
        )

    def post_proto(
        self, path: str, protobuf_body: bytes, *, im_host: str | None = None
    ) -> bytes:
        host = self._im_host(im_host)
        pacer = pacer_of(self.http) if path in ep_direct.IM_ACTION_PATHS else None
        if pacer is not None:
            pacer.wait(cleanup=ep_direct.IM_ACTION_PATHS[path])
        r = self.http.raw_request(
            "POST",
            f"https://{host}{path}",
            data=protobuf_body,
            headers={
                "User-Agent": resolve_ua(self.http, self._get_ua),
                "Referer": f"{config.API_BASE}/messages",
                "Origin": config.API_BASE,
                "Content-Type": "application/x-protobuf",
                "Accept": "application/x-protobuf",
            },
            timeout=config.DEFAULT_TIMEOUT,
            repeatable=path in ep_direct.IM_READ_PATHS,
        )
        if r.status_code in (401, 403):
            turned_away = exceptions.AuthError(f"IM auth error ({r.status_code})")
            if pacer is not None:
                pacer.saw_error(turned_away)
            raise turned_away
        if r.status_code != 200:
            raise exceptions.InvalidResponse(f"IM request failed (status {r.status_code})")
        return bytes(r.content)

    def inbox_raw(self, protobuf_body: bytes, *, im_host: str | None = None) -> bytes:
        return self.post_proto(ep_direct.IM_PATH_INBOX_COMBO, protobuf_body, im_host=im_host)

    def inbox(
        self,
        *,
        inbox_types: tuple[int, ...] = (0, 1),
        cursor: int = 0,
        limit: int = 50,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_inbox_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            inbox_types=inbox_types,
            cursor=cursor,
            limit=limit,
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_INBOX_COMBO, envelope, im_host=im_host)
        )

    def conversations(
        self,
        *,
        sort_type: int = SORT_ACTIVE_TIME,
        cursor: int = 0,
        con_type: int | None = None,
        limit: int = 50,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_conversations_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            sort_type=sort_type,
            cursor=cursor,
            con_type=con_type,
            limit=limit,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_CONVERSATIONS, envelope, im_host=im_host)
        )

    def conversation_info(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_conversation_info_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_CONVERSATION_INFO, envelope, im_host=im_host)
        )

    def create_conversation(
        self,
        participants: builtins.list[int],
        *,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        persistent: bool = True,
        idempotent_id: str = "",
        name: str = "",
        avatar_uri: str = "",
        description: str = "",
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_create_conversation_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            participants=participants,
            conversation_type=conversation_type,
            persistent=persistent,
            idempotent_id=idempotent_id,
            name=name,
            avatar_uri=avatar_uri,
            description=description,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_CREATE_CONVERSATION, envelope, im_host=im_host)
        )

    def messages(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        anchor_index: int = 0,
        limit: int = 50,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_messages_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            anchor_index=anchor_index,
            limit=limit,
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_MESSAGES, envelope, im_host=im_host)
        )

    def send(
        self,
        conversation_id: str,
        text: str = "",
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        message_type: int = 7,
        ticket: str = "",
        client_message_id: str | None = None,
        im_host: str | None = None,
        content: dict[str, Any] | None = None,
        content_pb: bytes = b"",
        scene: str = "",
        check: bool = False,
    ) -> IMResponse:
        envelope = ep_direct.build_im_send_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            text=text,
            conversation_type=conversation_type,
            message_type=message_type,
            ticket=ticket,
            client_message_id=client_message_id,
            content=content,
            content_pb=content_pb,
            scene=scene,
        )
        reply = decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_SEND, envelope, im_host=im_host)
        )
        if (pacer := pacer_of(self.http)) is not None and ep_direct.is_warning(reply):
            pacer.pause("TikTok refused the last message")
        if check:
            ep_direct.check_sent(reply)
        return reply

    def mark_read(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        read_message_index: int = 0,
        read_message_index_v2: int = 0,
        server_message_id: int = 0,
        ticket: str = "",
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_mark_read_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            read_message_index=read_message_index,
            read_message_index_v2=read_message_index_v2,
            server_message_id=server_message_id,
            ticket=ticket,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_MARK_READ, envelope, im_host=im_host)
        )

    def delete_conversation(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        last_message_index: int = 0,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_delete_conversation_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            last_message_index=last_message_index,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_DELETE_CONVERSATION, envelope, im_host=im_host)
        )

    def delete_message(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        message_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_delete_message_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            message_id=message_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_DELETE_MESSAGE, envelope, im_host=im_host)
        )

    def recall_message(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        server_message_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_recall_message_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            server_message_id=server_message_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_RECALL_MESSAGE, envelope, im_host=im_host)
        )

    def react(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        server_message_id: int,
        key: str,
        value: str = "",
        remove: bool = False,
        reaction_type: int = REACTION_TYPE_EMOJI,
        idempotent_id: str = "",
        client_message_id: str = "",
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        ticket: str = "",
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_react_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            server_message_id=server_message_id,
            key=key,
            value=value,
            remove=remove,
            reaction_type=reaction_type,
            idempotent_id=idempotent_id or str(self.own_id()),
            client_message_id=client_message_id,
            conversation_type=conversation_type,
            ticket=ticket,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_SET_PROPERTY, envelope, im_host=im_host)
        )

    def typing(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        typing: bool = True,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        scene: int = INPUT_SCENE_UNKNOWN,
        stay_time: int = 0,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_typing_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            typing=typing,
            conversation_type=conversation_type,
            scene=scene,
            stay_time=stay_time,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_INPUT_STATUS, envelope, im_host=im_host)
        )

    def own_id(self) -> int:
        """The numeric ID of the logged-in account, looked up once per login."""
        session = str(self.http.cookies.get("sessionid") or self.http.cookies.get("sid_tt") or "")
        if self._own is None or self._own[0] != session:
            self._own = (session, _account_id(exec_spec(self.http, ep_users.build_account_info())))
        return self._own[1]

    def upload_config(self, *, im_host: str | None = None) -> MediaUploadConfig:
        """Temporary permission to store one picture for a message."""
        envelope = ep_direct.build_im_upload_config_envelope(
            device_id=self._device_id(), device_platform=self._platform()
        )
        return _image_config(
            decode_response_envelope(
                self.post_proto(ep_direct.IM_PATH_UPLOAD_CONFIG, envelope, im_host=im_host)
            )
        )

    def share_post(
        self, conversation_id: str, video: Video, *, conversation_short_id: int, **options: Any
    ) -> IMResponse:
        return self.send(
            conversation_id,
            conversation_short_id=conversation_short_id,
            message_type=MSG_TYPE_POST,
            content=ep_direct.post_message_content(video),
            **options,
        )

    def send_picture(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        uri: str,
        decrypt_key: str,
        width: int,
        height: int,
        **options: Any,
    ) -> IMResponse:
        """Send a picture that was already stored with the settings from `upload_config`."""
        return self.send(
            conversation_id,
            conversation_short_id=conversation_short_id,
            message_type=MSG_TYPE_PICTURE,
            content_pb=encode_picture_content(
                uri=uri, decrypt_key=decrypt_key, width=width, height=height
            ),
            scene="private_image",
            **options,
        )

    def stream_events(
        self,
        *,
        include_own: bool = False,
        max_events: int = 0,
        duration_s: float = 0.0,
        recv_timeout: float = 5.0,
        max_reconnects: int | None = 10,
        on_reconnect: Callable[[LiveReconnect], Any] | None = None,
        stop: Callable[[], bool] | None = None,
        im_host: str | None = None,
    ) -> Iterator[DirectEvent]:
        state = DirectStreamState(
            own_id=self.own_id(),
            max_events=max_events,
            duration_s=duration_s,
            max_reconnects=max_reconnects,
            stop=stop,
            closed=lambda: bool(getattr(self.http, "closed", False)),
        )
        first = self.inbox(
            inbox_types=(0,), cursor=int(time.time() * 1_000_000), limit=1, im_host=im_host
        )
        _inbox_page(first, 0)
        state.start_at(_start_time(first))
        state.include_own = include_own
        while not state.finished():
            try:
                yield from self._read_socket(state, recv_timeout, im_host)
                continue
            except DROPS as exc:
                error = exc
            if state.finished():
                return
            retry = state.next_try(error)
            if on_reconnect is not None:
                on_reconnect(retry)
            for nap in state.naps(retry.delay):
                time.sleep(nap)

    def _ws_address(self, im_host: str | None) -> tuple[str, dict[str, Any]]:
        device_id = self._device_id() or str(secrets.randbelow(9 * 10**18) + 10**18)
        options = {
            "headers": {
                "User-Agent": resolve_ua(self.http, self._get_ua),
                "Origin": config.API_BASE,
            },
            "timeout": config.DEFAULT_TIMEOUT,
        }
        return ep_direct.im_ws_url(device_id, im_host=self._im_host(im_host)), options

    def _read_socket(
        self, state: DirectStreamState, recv_timeout: float, im_host: str | None
    ) -> Iterator[DirectEvent]:
        """Yield events from one WebSocket until the stream finishes or the connection drops."""
        url, options = self._ws_address(im_host)
        ws = self.http.ws_connect(url, **options)
        try:
            state.connected(HEARTBEAT_MS)
            ws.send_str(HEARTBEAT)
            state.behind = True  # the socket is open, so asking now leaves no gap
            while not state.finished():
                if state.behind:
                    yield from self._catch_up(state, im_host)
                if state.heartbeat_due():
                    ws.send_str(HEARTBEAT)
                try:
                    raw, flags = ws.recv(timeout=state.wait(recv_timeout))
                except RECV_ERRORS as exc:
                    state.check_timeout(exc)
                else:
                    yield from state.new([state.read_frame(bytes(raw), flags)])
        finally:
            with contextlib.suppress(Exception):
                ws.close()

    def _catch_up(self, state: DirectStreamState, im_host: str | None) -> Iterator[DirectEvent]:
        """Yield the messages that arrived while nothing was listening."""
        state.behind = False
        for inbox_type in INBOXES:
            done = False
            while not done and not state.finished():
                reply = self.inbox(
                    inbox_types=(inbox_type,),
                    cursor=state.positions[inbox_type],
                    limit=50,
                    im_host=im_host,
                )
                page = _inbox_page(reply, inbox_type)
                if page is None:
                    break
                yield from state.new(state.read_inbox(page))
                done = state.caught_up(page)


class AsyncDirectService:
    """Native async Direct Messages (ByteDance IM protobuf + contact relations)."""

    def __init__(
        self,
        http: AsyncHttpClient,
        *,
        get_im_host: Callable[[], str] | None = None,
        get_device_id: Callable[[], str] | None = None,
        get_device: Callable[[], DeviceProfile | None] | None = None,
        get_ua: Callable[[], str | None] | None = None,
    ):
        self.http = http
        self._get_im_host = get_im_host
        self._get_device_id = get_device_id
        self._get_device = get_device
        self._get_ua = get_ua
        self._own: tuple[str, int] | None = None

    def _im_host(self, im_host: str | None) -> str:
        if im_host:
            return im_host
        if self._get_im_host is not None:
            return self._get_im_host()
        return "im-api-sg.tiktok.com"

    def _device_id(self) -> str:
        if self._get_device_id is not None:
            return self._get_device_id()
        return self.http.device_id or ""

    def _platform(self) -> str:
        return resolve_device_platform(self.http, self._get_device)

    async def relations(
        self,
        *,
        count: int = 30,
        min_time: int = 0,
        max_time: int = 0,
        source: str = "share",
        with_fstatus: int = 1,
    ) -> dict[str, Any]:
        return await async_exec_spec(
            self.http,
            ep_direct.build_direct_relations(
                count=count,
                min_time=min_time,
                max_time=max_time,
                source=source,
                with_fstatus=with_fstatus,
            ),
        )

    async def post_proto(
        self, path: str, protobuf_body: bytes, *, im_host: str | None = None
    ) -> bytes:
        host = self._im_host(im_host)
        pacer = pacer_of(self.http) if path in ep_direct.IM_ACTION_PATHS else None
        if pacer is not None:
            await pacer.wait_async(cleanup=ep_direct.IM_ACTION_PATHS[path])
        r = await self.http.raw_request(
            "POST",
            f"https://{host}{path}",
            data=protobuf_body,
            headers={
                "User-Agent": resolve_ua(self.http, self._get_ua),
                "Referer": f"{config.API_BASE}/messages",
                "Origin": config.API_BASE,
                "Content-Type": "application/x-protobuf",
                "Accept": "application/x-protobuf",
            },
            timeout=config.DEFAULT_TIMEOUT,
            repeatable=path in ep_direct.IM_READ_PATHS,
        )
        if r.status_code in (401, 403):
            turned_away = exceptions.AuthError(f"IM auth error ({r.status_code})")
            if pacer is not None:
                pacer.saw_error(turned_away)
            raise turned_away
        if r.status_code != 200:
            raise exceptions.InvalidResponse(f"IM request failed (status {r.status_code})")
        return bytes(r.content)

    async def inbox_raw(self, protobuf_body: bytes, *, im_host: str | None = None) -> bytes:
        return await self.post_proto(
            ep_direct.IM_PATH_INBOX_COMBO, protobuf_body, im_host=im_host
        )

    async def inbox(
        self,
        *,
        inbox_types: tuple[int, ...] = (0, 1),
        cursor: int = 0,
        limit: int = 50,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_inbox_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            inbox_types=inbox_types,
            cursor=cursor,
            limit=limit,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_INBOX_COMBO, envelope, im_host=im_host)
        )

    async def conversations(
        self,
        *,
        sort_type: int = SORT_ACTIVE_TIME,
        cursor: int = 0,
        con_type: int | None = None,
        limit: int = 50,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_conversations_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            sort_type=sort_type,
            cursor=cursor,
            con_type=con_type,
            limit=limit,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_CONVERSATIONS, envelope, im_host=im_host)
        )

    async def conversation_info(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_conversation_info_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_CONVERSATION_INFO, envelope, im_host=im_host)
        )

    async def create_conversation(
        self,
        participants: builtins.list[int],
        *,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        persistent: bool = True,
        idempotent_id: str = "",
        name: str = "",
        avatar_uri: str = "",
        description: str = "",
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_create_conversation_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            participants=participants,
            conversation_type=conversation_type,
            persistent=persistent,
            idempotent_id=idempotent_id,
            name=name,
            avatar_uri=avatar_uri,
            description=description,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_CREATE_CONVERSATION, envelope, im_host=im_host)
        )

    async def messages(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        anchor_index: int = 0,
        limit: int = 50,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_messages_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            anchor_index=anchor_index,
            limit=limit,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_MESSAGES, envelope, im_host=im_host)
        )

    async def send(
        self,
        conversation_id: str,
        text: str = "",
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        message_type: int = 7,
        ticket: str = "",
        client_message_id: str | None = None,
        im_host: str | None = None,
        content: dict[str, Any] | None = None,
        content_pb: bytes = b"",
        scene: str = "",
        check: bool = False,
    ) -> IMResponse:
        envelope = ep_direct.build_im_send_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            text=text,
            conversation_type=conversation_type,
            message_type=message_type,
            ticket=ticket,
            client_message_id=client_message_id,
            content=content,
            content_pb=content_pb,
            scene=scene,
        )
        reply = decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_SEND, envelope, im_host=im_host)
        )
        if (pacer := pacer_of(self.http)) is not None and ep_direct.is_warning(reply):
            pacer.pause("TikTok refused the last message")
        if check:
            ep_direct.check_sent(reply)
        return reply

    async def mark_read(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        read_message_index: int = 0,
        read_message_index_v2: int = 0,
        server_message_id: int = 0,
        ticket: str = "",
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_mark_read_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            read_message_index=read_message_index,
            read_message_index_v2=read_message_index_v2,
            server_message_id=server_message_id,
            ticket=ticket,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_MARK_READ, envelope, im_host=im_host)
        )

    async def delete_conversation(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        last_message_index: int = 0,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_delete_conversation_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            last_message_index=last_message_index,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_DELETE_CONVERSATION, envelope, im_host=im_host)
        )

    async def delete_message(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        message_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_delete_message_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            message_id=message_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_DELETE_MESSAGE, envelope, im_host=im_host)
        )

    async def recall_message(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        server_message_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_recall_message_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            server_message_id=server_message_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_RECALL_MESSAGE, envelope, im_host=im_host)
        )

    async def react(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        server_message_id: int,
        key: str,
        value: str = "",
        remove: bool = False,
        reaction_type: int = REACTION_TYPE_EMOJI,
        idempotent_id: str = "",
        client_message_id: str = "",
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        ticket: str = "",
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_react_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            server_message_id=server_message_id,
            key=key,
            value=value,
            remove=remove,
            reaction_type=reaction_type,
            idempotent_id=idempotent_id or str(await self.own_id()),
            client_message_id=client_message_id,
            conversation_type=conversation_type,
            ticket=ticket,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_SET_PROPERTY, envelope, im_host=im_host)
        )

    async def typing(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        typing: bool = True,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        scene: int = INPUT_SCENE_UNKNOWN,
        stay_time: int = 0,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_typing_envelope(
            device_id=self._device_id(),
            device_platform=self._platform(),
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            typing=typing,
            conversation_type=conversation_type,
            scene=scene,
            stay_time=stay_time,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_INPUT_STATUS, envelope, im_host=im_host)
        )

    async def own_id(self) -> int:
        """The numeric ID of the logged-in account, looked up once per login."""
        session = str(self.http.cookies.get("sessionid") or self.http.cookies.get("sid_tt") or "")
        if self._own is None or self._own[0] != session:
            self._own = (session, _account_id(await async_exec_spec(self.http, ep_users.build_account_info())))
        return self._own[1]

    async def upload_config(self, *, im_host: str | None = None) -> MediaUploadConfig:
        """Temporary permission to store one picture for a message."""
        envelope = ep_direct.build_im_upload_config_envelope(
            device_id=self._device_id(), device_platform=self._platform()
        )
        return _image_config(
            decode_response_envelope(
                await self.post_proto(ep_direct.IM_PATH_UPLOAD_CONFIG, envelope, im_host=im_host)
            )
        )

    async def share_post(
        self, conversation_id: str, video: Video, *, conversation_short_id: int, **options: Any
    ) -> IMResponse:
        return await self.send(
            conversation_id,
            conversation_short_id=conversation_short_id,
            message_type=MSG_TYPE_POST,
            content=ep_direct.post_message_content(video),
            **options,
        )

    async def send_picture(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        uri: str,
        decrypt_key: str,
        width: int,
        height: int,
        **options: Any,
    ) -> IMResponse:
        """Send a picture that was already stored with the settings from `upload_config`."""
        return await self.send(
            conversation_id,
            conversation_short_id=conversation_short_id,
            message_type=MSG_TYPE_PICTURE,
            content_pb=encode_picture_content(
                uri=uri, decrypt_key=decrypt_key, width=width, height=height
            ),
            scene="private_image",
            **options,
        )

    async def stream_events(
        self,
        *,
        include_own: bool = False,
        max_events: int = 0,
        duration_s: float = 0.0,
        recv_timeout: float = 5.0,
        max_reconnects: int | None = 10,
        on_reconnect: Callable[[LiveReconnect], Any] | None = None,
        stop: Callable[[], bool] | None = None,
        im_host: str | None = None,
    ) -> AsyncIterator[DirectEvent]:
        state = DirectStreamState(
            own_id=await self.own_id(),
            max_events=max_events,
            duration_s=duration_s,
            max_reconnects=max_reconnects,
            stop=stop,
            closed=lambda: bool(getattr(self.http, "closed", False)),
        )
        first = await self.inbox(
            inbox_types=(0,), cursor=int(time.time() * 1_000_000), limit=1, im_host=im_host
        )
        _inbox_page(first, 0)
        state.start_at(_start_time(first))
        state.include_own = include_own
        while not state.finished():
            try:
                async with aclosing(self._read_socket(state, recv_timeout, im_host)) as events:
                    async for event in events:
                        yield event
                continue
            except DROPS as exc:
                error = exc
            if state.finished():
                return
            retry = state.next_try(error)
            if on_reconnect is not None:
                result = on_reconnect(retry)
                if inspect.isawaitable(result):
                    await result
            for nap in state.naps(retry.delay):
                await asyncio.sleep(nap)

    def _ws_address(self, im_host: str | None) -> tuple[str, dict[str, Any]]:
        device_id = self._device_id() or str(secrets.randbelow(9 * 10**18) + 10**18)
        options = {
            "headers": {
                "User-Agent": resolve_ua(self.http, self._get_ua),
                "Origin": config.API_BASE,
            },
            "timeout": config.DEFAULT_TIMEOUT,
        }
        return ep_direct.im_ws_url(device_id, im_host=self._im_host(im_host)), options

    async def _read_socket(
        self, state: DirectStreamState, recv_timeout: float, im_host: str | None
    ) -> AsyncGenerator[DirectEvent, None]:
        """Yield events from one WebSocket until the stream finishes or the connection drops."""
        url, options = self._ws_address(im_host)
        async with self.http.ws_connect(url, **options) as ws:
            state.connected(HEARTBEAT_MS)
            await ws.send_str(HEARTBEAT)
            state.behind = True  # the socket is open, so asking now leaves no gap
            while not state.finished():
                if state.behind:
                    async with aclosing(self._catch_up(state, im_host)) as missed:
                        async for event in missed:
                            yield event
                if state.heartbeat_due():
                    await ws.send_str(HEARTBEAT)
                try:
                    raw, flags = await ws.recv(timeout=state.wait(recv_timeout))
                except RECV_ERRORS as exc:
                    state.check_timeout(exc)
                else:
                    for event in state.new([state.read_frame(bytes(raw), flags)]):
                        yield event

    async def _catch_up(self, state: DirectStreamState, im_host: str | None) -> AsyncGenerator[DirectEvent, None]:
        """Yield the messages that arrived while nothing was listening."""
        state.behind = False
        for inbox_type in INBOXES:
            done = False
            while not done and not state.finished():
                reply = await self.inbox(
                    inbox_types=(inbox_type,),
                    cursor=state.positions[inbox_type],
                    limit=50,
                    im_host=im_host,
                )
                page = _inbox_page(reply, inbox_type)
                if page is None:
                    break
                for event in state.new(state.read_inbox(page)):
                    yield event
                done = state.caught_up(page)
