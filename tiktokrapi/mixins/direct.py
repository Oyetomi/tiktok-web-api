"""Direct Messages (IM) mixin.

HTTP paths and protobuf wire tags verified from `tiktok-48-4-2.apk`
(`classes8/9/11/12/13/20/25/41.dex`); `cmd=204` (`direct_inbox`) and `cmd=2006`
(`direct_conversations`) live-verified against `im-api-sg.tiktok.com` (`status=0 OK`).
"""
from __future__ import annotations

from typing import Any

from .. import config, exceptions
from ..endpoints import direct as ep_direct
from ..im_proto import (
    CONV_TYPE_ONE_TO_ONE,
    INPUT_SCENE_UNKNOWN,
    REACTION_TYPE_EMOJI,
    SORT_ACTIVE_TIME,
    IMResponse,
    decode_response_envelope,
)
from ._base import _ClientMixinBase, exec_spec


class DirectMixin(_ClientMixinBase):
    def direct_relations(
        self,
        *,
        count: int = 30,
        min_time: int = 0,
        max_time: int = 0,
        source: str = "share",
        with_fstatus: int = 1,
    ) -> dict[str, Any]:
        """Fetch DM spotlight/contact relations via `/api/im/spotlight/relation/` (requires login)."""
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

    def _resolve_im_host(self, im_host: str | None) -> str:
        return im_host or getattr(self, "im_host", None) or "im-api-sg.tiktok.com"

    def _post_im_proto(
        self,
        path: str,
        protobuf_body: bytes,
        *,
        im_host: str | None = None,
    ) -> bytes:
        host = self._resolve_im_host(im_host)
        url = f"https://{host}{path}"
        headers = {
            "User-Agent": self.ua,
            "Referer": f"{config.API_BASE}/messages",
            "Origin": config.API_BASE,
            "Content-Type": "application/x-protobuf",
            "Accept": "application/x-protobuf",
        }
        r = self.http.raw_request(
            "POST",
            url,
            data=protobuf_body,
            headers=headers,
            timeout=config.DEFAULT_TIMEOUT,
            repeatable=path in ep_direct.IM_READ_PATHS,
        )
        if r.status_code in (401, 403):
            raise exceptions.AuthError(f"IM auth error ({r.status_code})")
        if r.status_code != 200:
            raise exceptions.InvalidResponse(f"IM request failed (status {r.status_code})")
        return bytes(r.content)

    def direct_inbox_raw(
        self,
        protobuf_body: bytes,
        *,
        im_host: str | None = None,
    ) -> bytes:
        """Send a raw protobuf request to `/v1/message/get_by_user_combo` and return raw bytes."""
        return self._post_im_proto(ep_direct.IM_PATH_INBOX_COMBO, protobuf_body, im_host=im_host)

    def direct_inbox(
        self,
        *,
        inbox_types: tuple[int, ...] = (0, 1),
        cursor: int = 0,
        limit: int = 50,
        im_host: str | None = None,
    ) -> IMResponse:
        """Fetch DM inbox via `POST /v1/message/get_by_user_combo` (protobuf cmd=204)."""
        envelope = ep_direct.build_im_inbox_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
            inbox_types=inbox_types,
            cursor=cursor,
            limit=limit,
        )
        raw = self._post_im_proto(ep_direct.IM_PATH_INBOX_COMBO, envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_conversations(
        self,
        *,
        sort_type: int = SORT_ACTIVE_TIME,
        cursor: int = 0,
        con_type: int | None = None,
        limit: int = 50,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        """List DM conversations via `POST /v1/conversation/list` (cmd=2006, live-verified)."""
        envelope = ep_direct.build_im_conversations_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
            sort_type=sort_type,
            cursor=cursor,
            con_type=con_type,
            limit=limit,
            inbox_type=inbox_type,
        )
        raw = self._post_im_proto(ep_direct.IM_PATH_CONVERSATIONS, envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_conversation_info(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        """Fetch metadata for a conversation via `POST /v2/conversation/get_info` (cmd=608)."""
        envelope = ep_direct.build_im_conversation_info_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        raw = self._post_im_proto(ep_direct.IM_PATH_CONVERSATION_INFO, envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_create_conversation(
        self,
        participants: list[int],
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
        """Create or fetch a 1:1 / group DM thread via `POST /v2/conversation/create` (cmd=609)."""
        envelope = ep_direct.build_im_create_conversation_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
            participants=participants,
            conversation_type=conversation_type,
            persistent=persistent,
            idempotent_id=idempotent_id,
            name=name,
            avatar_uri=avatar_uri,
            description=description,
            inbox_type=inbox_type,
        )
        raw = self._post_im_proto(ep_direct.IM_PATH_CREATE_CONVERSATION, envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_messages(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        anchor_index: int = 0,
        limit: int = 50,
        im_host: str | None = None,
    ) -> IMResponse:
        """Fetch messages in a specific conversation (cmd=301; decoded into `conversation_messages`)."""
        envelope = ep_direct.build_im_messages_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            anchor_index=anchor_index,
            limit=limit,
        )
        raw = self._post_im_proto(ep_direct.IM_PATH_MESSAGES, envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_send(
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
        """Send a text DM via `POST /v1/message/send` (cmd=100; decoded into `send_result`)."""
        envelope = ep_direct.build_im_send_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            text=text,
            conversation_type=conversation_type,
            message_type=message_type,
            ticket=ticket,
            client_message_id=client_message_id,
        )
        raw = self._post_im_proto(ep_direct.IM_PATH_SEND, envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_mark_read(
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
        """Mark a conversation as read via `POST /v1/conversation/mark_read` (cmd=604)."""
        envelope = ep_direct.build_im_mark_read_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            read_message_index=read_message_index,
            read_message_index_v2=read_message_index_v2,
            server_message_id=server_message_id,
            ticket=ticket,
            inbox_type=inbox_type,
        )
        raw = self._post_im_proto(ep_direct.IM_PATH_MARK_READ, envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_delete_conversation(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        last_message_index: int = 0,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        """Delete a conversation locally via `POST /v1/conversation/delete` (cmd=603)."""
        envelope = ep_direct.build_im_delete_conversation_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            last_message_index=last_message_index,
            inbox_type=inbox_type,
        )
        raw = self._post_im_proto(ep_direct.IM_PATH_DELETE_CONVERSATION, envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_delete_message(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        message_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        """Delete a message locally via `POST /v1/message/delete` (cmd=701)."""
        envelope = ep_direct.build_im_delete_message_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            message_id=message_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        raw = self._post_im_proto(ep_direct.IM_PATH_DELETE_MESSAGE, envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_recall_message(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        server_message_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        """Unsend/recall a sent message via `POST /v1/message/recall` (cmd=702)."""
        envelope = ep_direct.build_im_recall_message_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            server_message_id=server_message_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        raw = self._post_im_proto(ep_direct.IM_PATH_RECALL_MESSAGE, envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_react(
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
        """Add or remove an emoji reaction on a DM via `POST /v1/message/set_property` (cmd=705)."""
        envelope = ep_direct.build_im_react_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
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
        raw = self._post_im_proto(ep_direct.IM_PATH_SET_PROPERTY, envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_typing(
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
        """Send a typing / clear-input indicator via `POST /v1/client/input_status` (cmd=411)."""
        envelope = ep_direct.build_im_typing_envelope(
            device_id=self.device_id,
            device_platform=self.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            typing=typing,
            conversation_type=conversation_type,
            scene=scene,
            stay_time=stay_time,
            inbox_type=inbox_type,
        )
        raw = self._post_im_proto(ep_direct.IM_PATH_INPUT_STATUS, envelope, im_host=im_host)
        return decode_response_envelope(raw)
