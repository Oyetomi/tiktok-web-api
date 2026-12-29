"""Direct Messages (IM) mixin.

Endpoints verified from live `/messages` capture (2026-12-28) and protobuf wire tags
verified from `tiktok-48-4-2.apk` (`classes9.dex`, `com.bytedance.im.core.proto.*`).
"""
from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, Any

from .. import config, exceptions
from ..im_proto import (
    CMD_GET_MESSAGES_BY_USER_COMBO,
    CMD_MESSAGES_IN_CONVERSATION,
    CMD_SEND_MESSAGE,
    IMResponse,
    decode_response_envelope,
    encode_messages_in_conversation_body,
    encode_messages_per_user_combo_body,
    encode_request_envelope,
    encode_send_message_body,
)

if TYPE_CHECKING:
    from .. import Client

_SEQ = itertools.count(10001)


class DirectMixin:
    self: Client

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
        return self.http.request(
            "/api/im/spotlight/relation/",
            params={
                "count": count,
                "min_time": min_time,
                "max_time": max_time,
                "source": source,
                "with_fstatus": with_fstatus,
            },
            from_page="messages",
            referer=f"{config.API_BASE}/messages",
        )

    def _post_im_proto(
        self,
        path: str,
        protobuf_body: bytes,
        *,
        im_host: str = "im-api-sg.tiktok.com",
    ) -> bytes:
        url = f"https://{im_host}{path}"
        headers = {
            "User-Agent": self.ua,
            "Referer": f"{config.API_BASE}/messages",
            "Origin": config.API_BASE,
            "Content-Type": "application/x-protobuf",
            "Accept": "application/x-protobuf",
        }
        r = self.http.session.post(
            url,
            data=protobuf_body,
            headers=headers,
            timeout=config.DEFAULT_TIMEOUT,
        )
        self.http._ingest_set_cookie(r)
        if r.status_code in (401, 403):
            raise exceptions.AuthError(f"IM auth error ({r.status_code})")
        if r.status_code != 200:
            raise exceptions.InvalidResponse(f"IM request failed (status {r.status_code})")
        return bytes(r.content)

    def direct_inbox_raw(
        self,
        protobuf_body: bytes,
        *,
        im_host: str = "im-api-sg.tiktok.com",
    ) -> bytes:
        """Send a raw protobuf request to `/v1/message/get_by_user_combo` and return raw bytes."""
        return self._post_im_proto("/v1/message/get_by_user_combo", protobuf_body, im_host=im_host)

    def direct_inbox(
        self,
        *,
        inbox_types: tuple[int, ...] = (0, 1),
        cursor: int = 0,
        limit: int = 50,
        im_host: str = "im-api-sg.tiktok.com",
    ) -> IMResponse:
        """Fetch DM inbox via `POST /v1/message/get_by_user_combo` (protobuf cmd=204)."""
        body = encode_messages_per_user_combo_body(
            inbox_types=inbox_types, cursor=cursor, limit=limit
        )
        envelope = encode_request_envelope(
            cmd=CMD_GET_MESSAGES_BY_USER_COMBO,
            sequence_id=next(_SEQ),
            body_field_tag=CMD_GET_MESSAGES_BY_USER_COMBO,
            body_bytes=body,
            device_id=self.device_id,
            device_platform=self.device.device_platform,
        )
        raw = self._post_im_proto("/v1/message/get_by_user_combo", envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_messages(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = 1,
        anchor_index: int = 0,
        limit: int = 50,
        im_host: str = "im-api-sg.tiktok.com",
    ) -> IMResponse:
        """Fetch messages in a specific conversation (protobuf cmd=301)."""
        body = encode_messages_in_conversation_body(
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            anchor_index=anchor_index,
            limit=limit,
        )
        envelope = encode_request_envelope(
            cmd=CMD_MESSAGES_IN_CONVERSATION,
            sequence_id=next(_SEQ),
            body_field_tag=CMD_MESSAGES_IN_CONVERSATION,
            body_bytes=body,
            device_id=self.device_id,
            device_platform=self.device.device_platform,
        )
        raw = self._post_im_proto("/v1/message/get_by_conversation", envelope, im_host=im_host)
        return decode_response_envelope(raw)

    def direct_send(
        self,
        conversation_id: str,
        text: str,
        *,
        conversation_short_id: int,
        conversation_type: int = 1,
        message_type: int = 7,
        ticket: str = "",
        client_message_id: str | None = None,
        im_host: str = "im-api-sg.tiktok.com",
    ) -> IMResponse:
        """Send a text DM via `POST /v1/message/send` (protobuf cmd=100)."""
        body = encode_send_message_body(
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            text=text,
            conversation_type=conversation_type,
            message_type=message_type,
            ticket=ticket,
            client_message_id=client_message_id,
        )
        envelope = encode_request_envelope(
            cmd=CMD_SEND_MESSAGE,
            sequence_id=next(_SEQ),
            body_field_tag=CMD_SEND_MESSAGE,
            body_bytes=body,
            device_id=self.device_id,
            device_platform=self.device.device_platform,
        )
        raw = self._post_im_proto("/v1/message/send", envelope, im_host=im_host)
        return decode_response_envelope(raw)
