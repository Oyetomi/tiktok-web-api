"""Minimal zero-dependency protobuf codec for TikTok / ByteDance IM.

All field tags and wire types verified directly from `tiktok-48-4-2.apk` (`classes9.dex`:
`com.bytedance.im.core.proto.{Request,RequestBody,Response,ResponseBody,
MessagesPerUserComboRequestBody,MessagesPerUserInboxRequest,
MessagesPerUserComboResponseBody,MessagePerUserInboxResponse,
SendMessageRequestBody,MessagesInConversationRequestBody}`).
"""
from __future__ import annotations

import contextlib
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

# Wire types
WIRE_VARINT = 0
WIRE_FIXED64 = 1
WIRE_BYTES = 2
WIRE_FIXED32 = 5

# Verified command IDs / RequestBody & ResponseBody field tags
CMD_SEND_MESSAGE = 100
CMD_GET_MESSAGES_BY_USER = 200
CMD_GET_MESSAGES_BY_USER_COMBO = 204
CMD_MESSAGES_IN_CONVERSATION = 301


def encode_varint(value: int) -> bytes:
    """Encode an unsigned (or 64-bit two's-complement signed) integer as protobuf varint."""
    if value < 0:
        value &= (1 << 64) - 1
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def decode_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 64:
            raise ValueError("Malformed protobuf varint")
    raise ValueError("Truncated protobuf varint")


def _tag(field_num: int, wire_type: int) -> bytes:
    return encode_varint((field_num << 3) | wire_type)


def field_varint(field_num: int, value: int) -> bytes:
    return _tag(field_num, WIRE_VARINT) + encode_varint(value)


def field_bytes(field_num: int, data: bytes) -> bytes:
    return _tag(field_num, WIRE_BYTES) + encode_varint(len(data)) + data


def field_str(field_num: int, text: str) -> bytes:
    return field_bytes(field_num, text.encode("utf-8"))


def field_map_str_str(field_num: int, mapping: dict[str, str]) -> bytes:
    out = bytearray()
    for k, v in mapping.items():
        entry = field_str(1, k) + field_str(2, v)
        out.extend(field_bytes(field_num, entry))
    return bytes(out)


def decode_fields(buf: bytes) -> list[tuple[int, int, Any]]:
    """Decode raw protobuf bytes into a list of (field_num, wire_type, value)."""
    pos = 0
    end = len(buf)
    fields: list[tuple[int, int, Any]] = []
    while pos < end:
        key, pos = decode_varint(buf, pos)
        field_num = key >> 3
        wire_type = key & 0x07
        if wire_type == WIRE_VARINT:
            val, pos = decode_varint(buf, pos)
            fields.append((field_num, wire_type, val))
        elif wire_type == WIRE_FIXED64:
            if pos + 8 > end:
                raise ValueError("Truncated fixed64")
            fields.append((field_num, wire_type, buf[pos : pos + 8]))
            pos += 8
        elif wire_type == WIRE_BYTES:
            length, pos = decode_varint(buf, pos)
            if pos + length > end:
                raise ValueError("Truncated length-delimited field")
            fields.append((field_num, wire_type, buf[pos : pos + length]))
            pos += length
        elif wire_type == WIRE_FIXED32:
            if pos + 4 > end:
                raise ValueError("Truncated fixed32")
            fields.append((field_num, wire_type, buf[pos : pos + 4]))
            pos += 4
        else:
            raise ValueError(f"Unsupported protobuf wire type: {wire_type}")
    return fields


def encode_request_envelope(
    *,
    cmd: int,
    sequence_id: int,
    body_field_tag: int,
    body_bytes: bytes,
    inbox_type: int = 0,
    device_id: str = "",
    sdk_version: str = "1.0.0",
    token: str = "",
    refer: int = 3,
    channel: str = "tiktok_web",
    device_platform: str = "web_pc",
    headers: dict[str, str] | None = None,
) -> bytes:
    """Encode outer `com.bytedance.im.core.proto.Request` wrapping `RequestBody`."""
    req_body = field_bytes(body_field_tag, body_bytes)
    parts = [
        field_varint(1, cmd),
        field_varint(2, sequence_id),
        field_str(3, sdk_version),
    ]
    if token:
        parts.append(field_str(4, token))
    parts.append(field_varint(5, refer))
    parts.append(field_varint(6, inbox_type))
    parts.append(field_bytes(8, req_body))
    if device_id:
        parts.append(field_str(9, device_id))
    if channel:
        parts.append(field_str(10, channel))
    if device_platform:
        parts.append(field_str(11, device_platform))
    if headers:
        parts.append(field_map_str_str(15, headers))
    return b"".join(parts)


def encode_messages_per_user_combo_body(
    *,
    inbox_types: tuple[int, ...] = (0, 1),
    cursor: int = 0,
    limit: int = 50,
) -> bytes:
    """Encode `MessagesPerUserComboRequestBody` (tag 1: repeated MessagesPerUserInboxRequest)."""
    parts = []
    for inbox_type in inbox_types:
        inbox_req = (
            field_varint(1, inbox_type)
            + field_varint(2, cursor)
            + field_varint(3, limit)
        )
        parts.append(field_bytes(1, inbox_req))
    return b"".join(parts)


def encode_send_message_body(
    *,
    conversation_id: str,
    conversation_short_id: int,
    text: str,
    conversation_type: int = 1,
    message_type: int = 7,
    ticket: str = "",
    client_message_id: str | None = None,
    ext: dict[str, str] | None = None,
) -> bytes:
    """Encode `SendMessageRequestBody` (cmd=100)."""
    content_json = json.dumps({"text": text}, separators=(",", ":"))
    parts = [
        field_str(1, conversation_id),
        field_varint(2, conversation_type),
        field_varint(3, conversation_short_id),
        field_str(4, content_json),
    ]
    if ext:
        parts.append(field_map_str_str(5, ext))
    parts.append(field_varint(6, message_type))
    if ticket:
        parts.append(field_str(7, ticket))
    parts.append(field_str(8, client_message_id or str(uuid.uuid4())))
    return b"".join(parts)


def encode_messages_in_conversation_body(
    *,
    conversation_id: str,
    conversation_short_id: int,
    conversation_type: int = 1,
    direction: int = 1,
    anchor_index: int = 0,
    limit: int = 50,
) -> bytes:
    """Encode `MessagesInConversationRequestBody` (cmd=301)."""
    return b"".join([
        field_str(1, conversation_id),
        field_varint(2, conversation_type),
        field_varint(3, conversation_short_id),
        field_varint(4, direction),
        field_varint(5, anchor_index),
        field_varint(6, limit),
    ])


@dataclass
class DirectMessage:
    """Decoded `com.bytedance.im.core.proto.MessageBody` (tags verified from tiktok-48-4-2.apk)."""

    conversation_id: str = ""
    conversation_type: int = 0
    server_message_id: int = 0
    index_in_conversation: int = 0
    conversation_short_id: int = 0
    message_type: int = 0
    sender: int = 0
    content: str = ""
    ext: dict[str, str] = field(default_factory=dict)
    create_time: int = 0
    version: int = 0
    status: int = 0
    sec_sender: str = ""

    @property
    def text(self) -> str:
        """Extract plain text from TikTok JSON `content` (`{"text": "..."}`) when present."""
        if not self.content:
            return ""
        try:
            parsed = json.loads(self.content)
            if isinstance(parsed, dict) and isinstance(parsed.get("text"), str):
                return parsed["text"]
        except Exception:
            pass
        return self.content


def _decode_map_entry(buf: bytes) -> tuple[str, str] | None:
    k, v = "", ""
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            k = val.decode("utf-8", "replace")
        elif fnum == 2 and wtype == WIRE_BYTES:
            v = val.decode("utf-8", "replace")
    return (k, v) if k else None


def decode_message_body(buf: bytes) -> DirectMessage:
    """Decode raw `MessageBody` protobuf bytes into a typed `DirectMessage`."""
    msg = DirectMessage()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            msg.conversation_id = val.decode("utf-8", "replace")
        elif fnum == 2 and wtype == WIRE_VARINT:
            msg.conversation_type = int(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            msg.server_message_id = int(val)
        elif fnum == 4 and wtype == WIRE_VARINT:
            msg.index_in_conversation = int(val)
        elif fnum == 5 and wtype == WIRE_VARINT:
            msg.conversation_short_id = int(val)
        elif fnum == 6 and wtype == WIRE_VARINT:
            msg.message_type = int(val)
        elif fnum == 7 and wtype == WIRE_VARINT:
            msg.sender = int(val)
        elif fnum == 8 and wtype == WIRE_BYTES:
            msg.content = val.decode("utf-8", "replace")
        elif fnum == 9 and wtype == WIRE_BYTES:
            entry = _decode_map_entry(val)
            if entry:
                msg.ext[entry[0]] = entry[1]
        elif fnum == 10 and wtype == WIRE_VARINT:
            msg.create_time = int(val)
        elif fnum == 11 and wtype == WIRE_VARINT:
            msg.version = int(val)
        elif fnum == 12 and wtype == WIRE_VARINT:
            msg.status = int(val)
        elif fnum == 14 and wtype == WIRE_BYTES:
            msg.sec_sender = val.decode("utf-8", "replace")
    return msg


@dataclass
class IMInboxPage:
    inbox_type: int = 0
    has_more: bool = False
    next_cursor: int = 0
    status_code: int = 0
    error_desc: str = ""
    raw_messages: list[bytes] = field(default_factory=list)
    messages: list[DirectMessage] = field(default_factory=list)


@dataclass
class IMResponse:
    cmd: int = 0
    sequence_id: int = 0
    status_code: int = 0
    error_desc: str = ""
    inbox_type: int = 0
    log_id: str = ""
    body_raw: bytes = b""
    inboxes: list[IMInboxPage] = field(default_factory=list)


def _decode_inbox_response(buf: bytes) -> IMInboxPage:
    page = IMInboxPage()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_VARINT:
            page.inbox_type = int(val)
        elif fnum in (2, 3) and wtype == WIRE_BYTES:
            page.raw_messages.append(val)
            with contextlib.suppress(Exception):
                page.messages.append(decode_message_body(val))
        elif fnum == 4 and wtype == WIRE_VARINT:
            page.has_more = bool(val)
        elif fnum == 5 and wtype == WIRE_VARINT:
            page.next_cursor = int(val)
        elif fnum == 7 and wtype == WIRE_VARINT:
            page.status_code = int(val)
        elif fnum == 8 and wtype == WIRE_BYTES:
            page.error_desc = val.decode("utf-8", "replace")
    return page


def decode_response_envelope(buf: bytes) -> IMResponse:
    """Decode `com.bytedance.im.core.proto.Response` and any `MessagesPerUserComboResponseBody`."""
    resp = IMResponse()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_VARINT:
            resp.cmd = int(val)
        elif fnum == 2 and wtype == WIRE_VARINT:
            resp.sequence_id = int(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            resp.status_code = int(val)
        elif fnum == 4 and wtype == WIRE_BYTES:
            resp.error_desc = val.decode("utf-8", "replace")
        elif fnum == 5 and wtype == WIRE_VARINT:
            resp.inbox_type = int(val)
        elif fnum == 6 and wtype == WIRE_BYTES:
            resp.body_raw = val
        elif fnum == 7 and wtype == WIRE_BYTES:
            resp.log_id = val.decode("utf-8", "replace")

    if resp.body_raw:
        for bfnum, bwtype, bval in decode_fields(resp.body_raw):
            if bfnum == CMD_GET_MESSAGES_BY_USER_COMBO and bwtype == WIRE_BYTES:
                for cfnum, cwtype, cval in decode_fields(bval):
                    if cfnum == 1 and cwtype == WIRE_BYTES:
                        resp.inboxes.append(_decode_inbox_response(cval))
    return resp
