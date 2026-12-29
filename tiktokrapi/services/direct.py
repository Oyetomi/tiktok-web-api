"""Synchronous and asynchronous Direct Messages (ByteDance IM protobuf) services."""
from __future__ import annotations

import builtins
from collections.abc import Callable
from typing import Any

from .. import config, exceptions
from ..async_http import AsyncHttpClient
from ..endpoints import direct as ep_direct
from ..http import HttpClient
from ..im_proto import (
    CONV_TYPE_ONE_TO_ONE,
    INPUT_SCENE_UNKNOWN,
    REACTION_TYPE_EMOJI,
    SORT_ACTIVE_TIME,
    IMResponse,
    decode_response_envelope,
)
from ..settings import DeviceProfile
from ._common import async_exec_spec, exec_spec, resolve_device_platform, resolve_ua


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
            raise exceptions.AuthError(f"IM auth error ({r.status_code})")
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
        text: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        message_type: int = 7,
        ticket: str = "",
        client_message_id: str | None = None,
        im_host: str | None = None,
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
        )
        return decode_response_envelope(
            self.post_proto(ep_direct.IM_PATH_SEND, envelope, im_host=im_host)
        )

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
            idempotent_id=idempotent_id,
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
            raise exceptions.AuthError(f"IM auth error ({r.status_code})")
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
        text: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        message_type: int = 7,
        ticket: str = "",
        client_message_id: str | None = None,
        im_host: str | None = None,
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
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_SEND, envelope, im_host=im_host)
        )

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
            idempotent_id=idempotent_id,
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
