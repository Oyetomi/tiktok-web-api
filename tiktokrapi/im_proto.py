"""Minimal zero-dependency protobuf codec for TikTok / ByteDance IM.

All command IDs, wire types, field tags, and enum values verified directly from
`tiktok-48-4-2.apk`:
  - `classes9.dex`: `Request`, `RequestBody` (`X.0HZq`), `Response`, `ResponseBody`,
    `MessagesPerUserComboRequestBody`, `MessagesPerUserInboxRequest`,
    `MessagesPerUserComboResponseBody`, `MessagePerUserInboxResponse`,
    `SendMessageRequestBody`, `MessagesInConversationRequestBody`,
    `CreateConversationV2RequestBody`, `GetConversationInfoV2RequestBody`,
    `GetUserConversationListRequestBody`, `MarkConversationReadRequestBody`,
    `DeleteConversationRequestBody`, `DeleteMessageRequestBody`,
    `RecallMessageRequestBody`, `ModifyMessagePropertyRequestBody`,
    `SendInputStatusRequestBody`, `X.0Hdd` (`InputStatus`), `X.0Hdf` (`InputStatusScene`),
    `X.0Hfa` (`ConversationSortType`).
  - `classes8.dex`: `X.0EZw` (`ConversationType`).
  - `classes11.dex`: `MessageBody`, `ConversationInfoV2`, `ConversationCoreInfo`.
  - `classes12.dex`: `GetConversationInfoV2ResponseBody` adapter (`X.0Mya`).
  - `classes13.dex` & `classes41.dex`: `SendMessageResponseBody` (`X.1P9I`),
    `MessagesInConversationResponseBody` (`X.1P9d`),
    `GetUserConversationListResponseBody` (`X.1P9Q`),
    `ModifyMessagePropertyResponseBody` (`X.1P9O`),
    `ModifyPropertyBody`, `ModifyPropertyContent`,
    `X.1P9B` (`ModifyPropertyOperation`), `X.1P8z` (`MessageReactionType`),
    `X.1P8y` (`ModifyPropertyStatus`), `X.1PFT` (`InboxPageCategory`),
    `X.1OqQ` (`FilterReason`).
  - `classes20.dex`: `CreateConversationV2ResponseBody` adapter (`X.0gGO`).
  - `classes25.dex`: `RecallMessageResponseBody` adapter (`X.0qMI`).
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

# Verified command IDs / RequestBody & ResponseBody field tags (`classes9.dex`)
CMD_SEND_MESSAGE = 100
CMD_GET_MESSAGES_BY_USER = 200
CMD_GET_MESSAGES_BY_USER_COMBO = 204
CMD_MESSAGES_IN_CONVERSATION = 301
CMD_SEND_INPUT_STATUS = 411
CMD_DELETE_CONVERSATION = 603
CMD_MARK_CONVERSATION_READ = 604
CMD_GET_CONVERSATION_INFO_V2 = 608
CMD_CREATE_CONVERSATION_V2 = 609
CMD_GET_CONVERSATION_INFO_LIST_V2 = 610
CMD_BATCH_MARK_CONVERSATION_READ = 613
CMD_DELETE_MESSAGE = 701
CMD_RECALL_MESSAGE = 702
CMD_MODIFY_MESSAGE_PROPERTY = 705
CMD_GET_STRANGER_CONVERSATION_LIST = 1000
CMD_GET_STRANGER_MESSAGES = 1001
CMD_GET_USER_CONVERSATION_LIST = 2006
CMD_MEDIA_UPLOAD_CONFIG = 2059
CMD_PIN_MESSAGE = 2203
CMD_UNPIN_MESSAGE = 2204
CMD_GET_PIN_MESSAGES = 2205

# Sent to us over the live connection
CMD_NEW_MESSAGE_NOTIFY = 500
CMD_INPUT_STATUS_NOTIFY = 510

# `MessageBody.message_type`
MSG_TYPE_TEXT = 7
MSG_TYPE_POST = 8
MSG_TYPE_NOTE = 15  # a system note without text, for example when a chat is opened
MSG_TYPE_PICTURE = 1802
MSG_TYPE_FIRST_COMMAND = 50_000  # types from here up are instructions to the app
MSG_TYPE_UNSENT = 50021
MSG_TYPE_REACTION = 70002

# `MessageBody.status`
MSG_STATUS_DELETED = 1  # only for the account that deleted it
MSG_STATUS_UNSENT = 3

# Verified enum constants (`tiktok-48-4-2.apk`)
# ConversationType (`classes8.dex`, X.0EZw)
CONV_TYPE_UNKNOWN = 0
CONV_TYPE_ONE_TO_ONE = 1
CONV_TYPE_GROUP = 2

# ConversationSortType (`classes9.dex`, X.0Hfa)
SORT_JOIN_TIME = 1
SORT_CREATED_TIME = 2
SORT_GROUP_NAME = 3
SORT_ACTIVE_TIME = 4

# InputStatus (`classes9.dex`, X.0Hdd)
INPUT_STATUS_TYPING = 3
INPUT_STATUS_CLEAR = 4

# InputStatusScene (`classes9.dex`, X.0Hdf)
INPUT_SCENE_UNKNOWN = 0
INPUT_SCENE_SMART_REPLY_USER = 1
INPUT_SCENE_SMART_REPLY_CREATOR = 2

# ModifyPropertyOperation (`classes41.dex`, X.1P9B)
PROP_OP_ADD = 0
PROP_OP_REMOVE = 1

# MessageReactionType (`classes41.dex`, X.1P8z)
REACTION_TYPE_UNKNOWN = 0
REACTION_TYPE_LEGACY_EMOJI = 1
REACTION_TYPE_EMOJI = 2
REACTION_TYPE_AI_MOJI = 3

# ModifyPropertyStatus (`classes41.dex`, X.1P8y)
MODIFY_PROPERTY_SUCCESS = 0
MODIFY_PROPERTY_REPEAT_REQUEST = 1
MODIFY_PROPERTY_INVALID_LENGTH = 2
MODIFY_PROPERTY_INVALID_REQUEST = 3
MODIFY_PROPERTY_CALLBACK_ERROR = 4
MODIFY_PROPERTY_INTERNAL_ERROR = 500

# InboxPageCategory (`classes41.dex`, X.1PFT)
INBOX_CATEGORY_NORMAL = 1
INBOX_CATEGORY_STRANGER_REQUEST = 2
INBOX_CATEGORY_STRANGER_FILTERED = 3

# FilterReason (`classes41.dex`, X.1OqQ)
RECEIVER_REFUSES = "receiver_permission_off"

FILTER_REASON_NONE = 0
FILTER_REASON_RISK = 1
FILTER_REASON_KEYWORD = 2
FILTER_REASON_CONTENT_RISK = 3
FILTER_REASON_HARASSER = 4
FILTER_REASON_USER_BANNED = 5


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


def field_bool(field_num: int, value: bool) -> bytes:
    return field_varint(field_num, 1 if value else 0)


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


# ---------------------------------------------------------------------------
# Request Encoders
# ---------------------------------------------------------------------------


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
    """Encode `MessagesPerUserComboRequestBody` (cmd=204)."""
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
    text: str = "",
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    message_type: int = 7,
    ticket: str = "",
    client_message_id: str | None = None,
    ext: dict[str, str] | None = None,
    content: dict[str, Any] | None = None,
    content_pb: bytes = b"",
    scene: str = "",
) -> bytes:
    """Encode `SendMessageRequestBody` (cmd=100).

    A message is `text`, or JSON `content` (a shared post), or protobuf `content_pb` (a picture).
    """
    if content_pb:
        content_json = ""
    else:
        content_json = json.dumps(
            {"text": text} if content is None else content, separators=(",", ":")
        )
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
    if content_pb:
        parts.append(field_bytes(13, content_pb))
    if scene:
        parts.append(field_str(14, scene))
    return b"".join(parts)


def encode_picture_content(*, uri: str, decrypt_key: str, width: int, height: int) -> bytes:
    """Encode `MessageContent.picture_card` for an image already stored with encryption."""
    size = field_varint(1, width) + field_varint(2, height)
    image = field_str(1, uri) + field_bytes(5, size) + field_str(6, decrypt_key)
    previews = ("You sent a \U0001f4f7", "sent a \U0001f4f7", "[Photo]")
    hint = b"".join(field_bytes(i, field_str(1, text)) for i, text in enumerate(previews, 1))
    extra = {
        "image_width": str(width),
        "image_height": str(height),
        "decrypt_key": decrypt_key,
        "quote_preview": "dm_cam_preview_photo",
        "sender_preview": "sender_preview",
    }
    query = field_bytes(1, field_str(1, uri) + field_map_str_str(2, extra))
    return field_bytes(4, field_bytes(1, image) + field_bytes(3, hint) + field_bytes(200, query))


def reaction_key(emoji: str) -> str:
    """TikTok's name for a reaction. A heart is the double-tap like, which has its own name."""
    if emoji.startswith("e:"):
        return emoji
    return "e:love" if emoji in ("\u2764", "\u2764\ufe0f", "love") else f"e:{emoji}"


def encode_messages_in_conversation_body(
    *,
    conversation_id: str,
    conversation_short_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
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


def encode_get_user_conversation_list_body(
    *,
    sort_type: int = SORT_ACTIVE_TIME,
    cursor: int = 0,
    con_type: int | None = None,
    limit: int = 50,
    include_role: int | None = None,
    exclude_role: int | None = None,
    include_removed_group: bool | None = None,
    with_cold: bool | None = None,
) -> bytes:
    """Encode `GetUserConversationListRequestBody` (cmd=2006, verified `classes9.dex`)."""
    parts = [
        field_varint(1, sort_type),
        field_varint(2, cursor),
    ]
    if con_type is not None:
        parts.append(field_varint(3, con_type))
    parts.append(field_varint(4, limit))
    if include_role is not None:
        parts.append(field_varint(5, include_role))
    if exclude_role is not None:
        parts.append(field_varint(6, exclude_role))
    if include_removed_group is not None:
        parts.append(field_bool(7, include_removed_group))
    if with_cold is not None:
        parts.append(field_bool(8, with_cold))
    return b"".join(parts)


def encode_get_conversation_info_v2_body(
    *,
    conversation_id: str,
    conversation_short_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    ext: dict[str, str] | None = None,
) -> bytes:
    """Encode `GetConversationInfoV2RequestBody` (cmd=608, verified `classes9.dex`)."""
    parts = [
        field_str(1, conversation_id),
        field_varint(2, conversation_short_id),
        field_varint(3, conversation_type),
    ]
    if ext:
        parts.append(field_map_str_str(4, ext))
    return b"".join(parts)


def encode_create_conversation_v2_body(
    *,
    participants: list[int],
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    persistent: bool = True,
    idempotent_id: str = "",
    name: str = "",
    avatar_uri: str = "",
    description: str = "",
    biz: str = "",
    channel: str = "",
    biz_ext: dict[str, str] | None = None,
    ext: dict[str, str] | None = None,
) -> bytes:
    """Encode `CreateConversationV2RequestBody` (cmd=609, verified `classes9.dex`)."""
    if not participants:
        raise ValueError("participants must contain at least one numeric user ID")
    parts = [field_varint(1, conversation_type)]
    for uid in participants:
        parts.append(field_varint(2, int(uid)))
    parts.append(field_bool(3, persistent))
    if idempotent_id:
        parts.append(field_str(4, idempotent_id))
    if name:
        parts.append(field_str(6, name))
    if avatar_uri:
        parts.append(field_str(7, avatar_uri))
    if description:
        parts.append(field_str(8, description))
    if biz_ext:
        parts.append(field_map_str_str(11, biz_ext))
    if biz:
        parts.append(field_str(12, biz))
    if channel:
        parts.append(field_str(13, channel))
    if ext:
        parts.append(field_map_str_str(14, ext))
    return b"".join(parts)


def encode_mark_conversation_read_body(
    *,
    conversation_id: str,
    conversation_short_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    read_message_index: int = 0,
    conv_unread_count: int = 0,
    total_unread_count: int = 0,
    read_message_index_v2: int = 0,
    read_badge_count: int = 0,
    ticket: str = "",
    server_message_id: int = 0,
) -> bytes:
    """Encode `MarkConversationReadRequestBody` (cmd=604, verified `classes9.dex`)."""
    parts = [
        field_str(1, conversation_id),
        field_varint(2, conversation_short_id),
        field_varint(3, conversation_type),
        field_varint(4, read_message_index),
    ]
    if conv_unread_count:
        parts.append(field_varint(5, conv_unread_count))
    if total_unread_count:
        parts.append(field_varint(6, total_unread_count))
    if read_message_index_v2:
        parts.append(field_varint(7, read_message_index_v2))
    if read_badge_count:
        parts.append(field_varint(8, read_badge_count))
    if ticket:
        parts.append(field_str(9, ticket))
    if server_message_id:
        parts.append(field_varint(10, server_message_id))
    return b"".join(parts)


def encode_delete_conversation_body(
    *,
    conversation_id: str,
    conversation_short_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    last_message_index: int = 0,
) -> bytes:
    """Encode `DeleteConversationRequestBody` (cmd=603, verified tags 1-4 `classes9.dex`)."""
    parts = [
        field_str(1, conversation_id),
        field_varint(2, conversation_short_id),
        field_varint(3, conversation_type),
    ]
    if last_message_index:
        parts.append(field_varint(4, last_message_index))
    return b"".join(parts)


def encode_delete_message_body(
    *,
    conversation_id: str,
    conversation_short_id: int,
    message_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
) -> bytes:
    """Encode `DeleteMessageRequestBody` (cmd=701, verified `classes9.dex`)."""
    return b"".join([
        field_str(1, conversation_id),
        field_varint(2, conversation_short_id),
        field_varint(3, conversation_type),
        field_varint(4, message_id),
    ])


def encode_recall_message_body(
    *,
    conversation_id: str,
    conversation_short_id: int,
    server_message_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    inbox_type: int = 0,
) -> bytes:
    """Encode `RecallMessageRequestBody` (cmd=702, verified `classes9.dex`)."""
    return b"".join([
        field_str(1, conversation_id),
        field_varint(2, conversation_short_id),
        field_varint(3, conversation_type),
        field_varint(4, server_message_id),
        field_varint(5, inbox_type),
    ])


def encode_modify_message_property_body(
    *,
    conversation_id: str,
    conversation_short_id: int,
    server_message_id: int,
    key: str,
    value: str = "",
    operation: int = PROP_OP_ADD,
    reaction_type: int = REACTION_TYPE_EMOJI,
    idempotent_id: str = "",
    client_message_id: str = "",
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    ticket: str = "",
) -> bytes:
    """Encode `ModifyMessagePropertyRequestBody` (cmd=705, verified `classes9.dex` & `classes41.dex`)."""
    content_parts = [
        field_varint(1, operation),
        field_str(2, key),
    ]
    if value:
        content_parts.append(field_str(3, value))
    if idempotent_id:
        content_parts.append(field_str(4, idempotent_id))
    content_parts.append(field_varint(5, reaction_type))
    content_bytes = b"".join(content_parts)

    prop_body_parts = [
        field_str(1, conversation_id),
        field_varint(2, conversation_type),
        field_varint(3, conversation_short_id),
        field_varint(4, server_message_id),
    ]
    if client_message_id:
        prop_body_parts.append(field_str(5, client_message_id))
    prop_body_parts.append(field_bytes(6, content_bytes))
    prop_body_bytes = b"".join(prop_body_parts)

    req_parts = [field_bytes(1, prop_body_bytes)]
    if ticket:
        req_parts.append(field_str(2, ticket))
    return b"".join(req_parts)


def encode_send_input_status_body(
    *,
    conversation_id: str,
    conversation_short_id: int,
    status: int = INPUT_STATUS_TYPING,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    scene: int = INPUT_SCENE_UNKNOWN,
    stay_time: int = 0,
    extra: dict[str, str] | None = None,
) -> bytes:
    """Encode `SendInputStatusRequestBody` (cmd=411, verified `classes9.dex`)."""
    parts = [
        field_str(1, conversation_id),
        field_varint(2, conversation_type),
        field_varint(3, conversation_short_id),
        field_varint(4, status),
    ]
    if extra:
        parts.append(field_map_str_str(5, extra))
    if scene:
        parts.append(field_varint(6, scene))
    if stay_time:
        parts.append(field_varint(7, stay_time))
    return b"".join(parts)


# ---------------------------------------------------------------------------
# Decoded Data Models & Decoders
# ---------------------------------------------------------------------------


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
    reactions: dict[str, list[int]] = field(default_factory=dict)  # emoji -> user IDs
    content_pb: bytes = b""

    @property
    def kind(self) -> str:
        """`text`, `post` (a shared TikTok post), `picture`, or `other`."""
        kinds = {MSG_TYPE_TEXT: "text", MSG_TYPE_POST: "post", MSG_TYPE_PICTURE: "picture"}
        return kinds.get(self.message_type, "other")

    @property
    def visible(self) -> bool:
        """False for TikTok's own bookkeeping and for messages you deleted, which apps don't show."""
        bookkeeping = self.message_type == MSG_TYPE_NOTE or self.message_type >= MSG_TYPE_FIRST_COMMAND
        return not bookkeeping and self.status != MSG_STATUS_DELETED

    @property
    def unsent(self) -> bool:
        return self.status == MSG_STATUS_UNSENT

    @property
    def post_id(self) -> str:
        """The ID of the shared TikTok post, or an empty string."""
        if self.message_type != MSG_TYPE_POST:
            return ""
        with contextlib.suppress(ValueError, AttributeError):
            return str(json.loads(self.content).get("itemId") or "")
        return ""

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


@dataclass
class ConversationCoreInfo:
    """Decoded `com.bytedance.im.core.proto.ConversationCoreInfo` (`classes11.dex`)."""

    conversation_id: str = ""
    conversation_short_id: int = 0
    conversation_type: int = 0
    info_version: int = 0
    name: str = ""
    desc: str = ""
    icon: str = ""
    inbox_type: int = 0
    notice: str = ""
    ext: dict[str, str] = field(default_factory=dict)
    owner: int = 0
    sec_owner: str = ""
    creator_uid: int = 0


@dataclass
class ConversationInfo:
    """Decoded `com.bytedance.im.core.proto.ConversationInfoV2` (`classes11.dex`)."""

    conversation_id: str = ""
    conversation_short_id: int = 0
    conversation_type: int = 0
    ticket: str = ""
    participants_count: int = 0
    is_participant: bool = False
    inbox_type: int = 0
    badge_count: int = 0
    badge_count_v2: int = 0
    badge_version: int = 0
    rank_version: int = 0
    core_info: ConversationCoreInfo | None = None


@dataclass
class SendMessageResult:
    """Decoded `SendMessageResponseBody` (cmd=100, `classes13.dex` / `X.1P9I`)."""

    server_message_id: int = 0
    extra_info: str = ""
    status: int = 0
    client_message_id: str = ""
    check_code: int = 0
    check_message: str = ""
    filtered_content: str = ""
    is_async_send: bool = False
    new_ticket: str = ""
    conversation: ConversationInfo | None = None
    inbox_page_category: int = INBOX_CATEGORY_NORMAL
    filter_reason: int = FILTER_REASON_NONE

    @property
    def refused(self) -> bool:
        """Whether TikTok rejected the message. The request itself still succeeds."""
        return self.check_code != 0 or self.status != 0

    @property
    def refused_by_receiver(self) -> bool:
        """The other person's privacy settings stopped the message, not a limit on this account."""
        return self.refused and self._notice()[0] == RECEIVER_REFUSES

    def _notice(self) -> tuple[str, str]:
        with contextlib.suppress(ValueError, AttributeError):
            info = json.loads(self.check_message).get("status_msg") or {}
            return str(info.get("notice_code") or ""), str((info.get("msg_content") or {}).get("tips") or "")
        return "", ""

    @property
    def refusal(self) -> str:
        """Why the message was rejected, in plain words. Empty when it was sent."""
        if not self.refused:
            return ""
        notice, tips = self._notice()
        if notice == RECEIVER_REFUSES:
            return "This person doesn't accept messages from you."
        if "{{" in tips:  # the app puts a link here, in the middle of the next sentence
            tips = tips.split("{{")[0].rpartition(". ")[0] + "."
        return tips or notice or f"TikTok gave no reason (code {self.check_code})."


@dataclass
class MediaUploadConfig:
    """Where and how to store a picture for a message (cmd=2059)."""

    kind: int = 0  # 1 image, 2 video, 3 audio, 4 file
    space: str = ""
    host: str = ""
    access_key: str = ""
    secret_key: str = field(default="", repr=False)
    session_token: str = field(default="", repr=False)


@dataclass
class ConversationMessagesPage:
    """Decoded `MessagesInConversationResponseBody` (cmd=301, `classes13.dex` / `X.1P9d`)."""

    messages: list[DirectMessage] = field(default_factory=list)
    next_cursor: int = 0
    has_more: bool = False
    messages_pb: list[bytes] = field(default_factory=list)


@dataclass
class ConversationListPage:
    """Decoded `GetUserConversationListResponseBody` (cmd=2006, `classes13.dex` / `X.1P9Q`)."""

    conversations: list[ConversationInfo] = field(default_factory=list)
    has_more: bool = False
    next_cursor: int = 0


@dataclass
class CreateConversationResult:
    """Decoded `CreateConversationV2ResponseBody` (cmd=609, `classes13.dex` / `X.0gGO`)."""

    conversation: ConversationInfo | None = None
    check_code: int = 0
    check_message: str = ""
    extra_info: str = ""
    status: int = 0
    is_existed: bool = False


@dataclass
class ModifyPropertyResult:
    """Decoded `ModifyMessagePropertyResponseBody` (cmd=705, `classes13.dex` / `X.1P9O`)."""

    status: int = 0
    version: int = 0


@dataclass
class RecallMessageResult:
    """Decoded `RecallMessageResponseBody` (cmd=702, `classes13.dex` / `X.0qMI`)."""

    recall_mode: int = 0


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
    body_fields: dict[int, list[Any]] = field(default_factory=dict)
    inboxes: list[IMInboxPage] = field(default_factory=list)
    send_result: SendMessageResult | None = None
    conversation_messages: ConversationMessagesPage | None = None
    conversation_list: ConversationListPage | None = None
    conversation_info: ConversationInfo | None = None
    create_conversation: CreateConversationResult | None = None
    modify_property: ModifyPropertyResult | None = None
    recall_result: RecallMessageResult | None = None
    server_time_ms: int = 0
    media_uploads: list[MediaUploadConfig] = field(default_factory=list)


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
        elif fnum == 15 and wtype == WIRE_BYTES:
            emoji, users = _decode_reaction(val)
            if users:  # TikTok keeps listing a reaction after everyone removed it
                msg.reactions[emoji] = users
        elif fnum == 20 and wtype == WIRE_BYTES:
            msg.content_pb = bytes(val)
    return msg


def _decode_reaction(buf: bytes) -> tuple[str, list[int]]:
    key, users = "", []
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            key = val.decode("utf-8", "replace")
        elif fnum == 2 and wtype == WIRE_BYTES:
            for _, item_type, item in decode_fields(val):
                if item_type == WIRE_BYTES:
                    users += [int(v) for n, w, v in decode_fields(item) if n == 1 and w == WIRE_VARINT]
    name = key.removeprefix("e:")
    return ("\u2764\ufe0f" if name == "love" else name), users


def _decode_media_upload(buf: bytes) -> MediaUploadConfig:
    names = {2: "space", 3: "host", 6: "access_key", 7: "session_token", 8: "secret_key"}
    config = MediaUploadConfig()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_VARINT:
            config.kind = int(val)
        elif fnum in names and wtype == WIRE_BYTES:
            setattr(config, names[fnum], val.decode("utf-8", "replace"))
    return config


def decode_conversation_core_info(buf: bytes) -> ConversationCoreInfo:
    """Decode `ConversationCoreInfo` (`classes11.dex`)."""
    core = ConversationCoreInfo()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            core.conversation_id = val.decode("utf-8", "replace")
        elif fnum == 2 and wtype == WIRE_VARINT:
            core.conversation_short_id = int(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            core.conversation_type = int(val)
        elif fnum == 4 and wtype == WIRE_VARINT:
            core.info_version = int(val)
        elif fnum == 5 and wtype == WIRE_BYTES:
            core.name = val.decode("utf-8", "replace")
        elif fnum == 6 and wtype == WIRE_BYTES:
            core.desc = val.decode("utf-8", "replace")
        elif fnum == 7 and wtype == WIRE_BYTES:
            core.icon = val.decode("utf-8", "replace")
        elif fnum == 8 and wtype == WIRE_VARINT:
            core.inbox_type = int(val)
        elif fnum == 9 and wtype == WIRE_BYTES:
            core.notice = val.decode("utf-8", "replace")
        elif fnum == 11 and wtype == WIRE_BYTES:
            entry = _decode_map_entry(val)
            if entry:
                core.ext[entry[0]] = entry[1]
        elif fnum == 12 and wtype == WIRE_VARINT:
            core.owner = int(val)
        elif fnum == 13 and wtype == WIRE_BYTES:
            core.sec_owner = val.decode("utf-8", "replace")
        elif fnum == 17 and wtype == WIRE_VARINT:
            core.creator_uid = int(val)
    return core


def decode_conversation_info(buf: bytes) -> ConversationInfo:
    """Decode `ConversationInfoV2` (`classes11.dex`)."""
    info = ConversationInfo()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            info.conversation_id = val.decode("utf-8", "replace")
        elif fnum == 2 and wtype == WIRE_VARINT:
            info.conversation_short_id = int(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            info.conversation_type = int(val)
        elif fnum == 4 and wtype == WIRE_BYTES:
            info.ticket = val.decode("utf-8", "replace")
        elif fnum == 7 and wtype == WIRE_VARINT:
            info.participants_count = int(val)
        elif fnum == 8 and wtype == WIRE_VARINT:
            info.is_participant = bool(val)
        elif fnum == 9 and wtype == WIRE_VARINT:
            info.inbox_type = int(val)
        elif fnum == 10 and wtype == WIRE_VARINT:
            info.badge_count = int(val)
        elif fnum == 11 and wtype == WIRE_VARINT:
            info.badge_count_v2 = int(val)
        elif fnum == 12 and wtype == WIRE_VARINT:
            info.badge_version = int(val)
        elif fnum == 13 and wtype == WIRE_VARINT:
            info.rank_version = int(val)
        elif fnum == 50 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                info.core_info = decode_conversation_core_info(val)
    return info


def decode_send_message_response(buf: bytes) -> SendMessageResult:
    """Decode `SendMessageResponseBody` (cmd=100, `X.1P9I`)."""
    res = SendMessageResult()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_VARINT:
            res.server_message_id = int(val)
        elif fnum == 2 and wtype == WIRE_BYTES:
            res.extra_info = val.decode("utf-8", "replace")
        elif fnum == 3 and wtype == WIRE_VARINT:
            res.status = int(val)
        elif fnum == 4 and wtype == WIRE_BYTES:
            res.client_message_id = val.decode("utf-8", "replace")
        elif fnum == 5 and wtype == WIRE_VARINT:
            res.check_code = int(val)
        elif fnum == 6 and wtype == WIRE_BYTES:
            res.check_message = val.decode("utf-8", "replace")
        elif fnum == 7 and wtype == WIRE_BYTES:
            res.filtered_content = val.decode("utf-8", "replace")
        elif fnum == 8 and wtype == WIRE_VARINT:
            res.is_async_send = bool(val)
        elif fnum == 9 and wtype == WIRE_BYTES:
            res.new_ticket = val.decode("utf-8", "replace")
        elif fnum == 10 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                res.conversation = decode_conversation_info(val)
        elif fnum == 12 and wtype == WIRE_VARINT:
            res.inbox_page_category = int(val)
        elif fnum == 13 and wtype == WIRE_VARINT:
            res.filter_reason = int(val)
    return res


def decode_messages_in_conversation_response(buf: bytes) -> ConversationMessagesPage:
    """Decode `MessagesInConversationResponseBody` (cmd=301, `X.1P9d`)."""
    page = ConversationMessagesPage()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                page.messages.append(decode_message_body(val))
        elif fnum == 2 and wtype == WIRE_VARINT:
            page.next_cursor = int(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            page.has_more = bool(val)
        elif fnum == 4 and wtype == WIRE_BYTES:
            page.messages_pb.append(val)
            with contextlib.suppress(Exception):
                page.messages.append(decode_message_body(val))
    return page


def decode_conversation_list_response(buf: bytes) -> ConversationListPage:
    """Decode `GetUserConversationListResponseBody` (cmd=2006, `X.1P9Q`)."""
    page = ConversationListPage()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                page.conversations.append(decode_conversation_info(val))
        elif fnum == 2 and wtype == WIRE_VARINT:
            page.has_more = bool(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            page.next_cursor = int(val)
    return page


def decode_create_conversation_response(buf: bytes) -> CreateConversationResult:
    """Decode `CreateConversationV2ResponseBody` (cmd=609, `X.0gGO`)."""
    res = CreateConversationResult()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                res.conversation = decode_conversation_info(val)
        elif fnum == 2 and wtype == WIRE_VARINT:
            res.check_code = int(val)
        elif fnum == 3 and wtype == WIRE_BYTES:
            res.check_message = val.decode("utf-8", "replace")
        elif fnum == 4 and wtype == WIRE_BYTES:
            res.extra_info = val.decode("utf-8", "replace")
        elif fnum == 5 and wtype == WIRE_VARINT:
            res.status = int(val)
        elif fnum == 6 and wtype == WIRE_VARINT:
            res.is_existed = bool(val)
    return res


def decode_modify_property_response(buf: bytes) -> ModifyPropertyResult:
    """Decode `ModifyMessagePropertyResponseBody` (cmd=705, `X.1P9O`)."""
    res = ModifyPropertyResult()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_VARINT:
            res.status = int(val)
        elif fnum == 2 and wtype == WIRE_VARINT:
            res.version = int(val)
    return res


def decode_recall_message_response(buf: bytes) -> RecallMessageResult:
    """Decode `RecallMessageResponseBody` (cmd=702, `X.0qMI`)."""
    res = RecallMessageResult()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_VARINT:
            res.recall_mode = int(val)
    return res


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
    """Decode `com.bytedance.im.core.proto.Response` and all verified `ResponseBody` payloads."""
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
        elif fnum == 10 and wtype == WIRE_VARINT:
            resp.server_time_ms = int(val)

    if resp.body_raw:
        for bfnum, bwtype, bval in decode_fields(resp.body_raw):
            resp.body_fields.setdefault(bfnum, []).append(bval)
            if bwtype != WIRE_BYTES:
                continue
            if bfnum == CMD_SEND_MESSAGE:
                resp.send_result = decode_send_message_response(bval)
            elif bfnum == CMD_GET_MESSAGES_BY_USER_COMBO:
                for cfnum, cwtype, cval in decode_fields(bval):
                    if cfnum == 1 and cwtype == WIRE_BYTES:
                        resp.inboxes.append(_decode_inbox_response(cval))
            elif bfnum == CMD_MESSAGES_IN_CONVERSATION:
                resp.conversation_messages = decode_messages_in_conversation_response(bval)
            elif bfnum == CMD_GET_CONVERSATION_INFO_V2:
                for cfnum, cwtype, cval in decode_fields(bval):
                    if cfnum == 1 and cwtype == WIRE_BYTES:
                        resp.conversation_info = decode_conversation_info(cval)
            elif bfnum == CMD_CREATE_CONVERSATION_V2:
                resp.create_conversation = decode_create_conversation_response(bval)
            elif bfnum == CMD_RECALL_MESSAGE:
                resp.recall_result = decode_recall_message_response(bval)
            elif bfnum == CMD_MODIFY_MESSAGE_PROPERTY:
                resp.modify_property = decode_modify_property_response(bval)
            elif bfnum == CMD_GET_USER_CONVERSATION_LIST:
                resp.conversation_list = decode_conversation_list_response(bval)
            elif bfnum == CMD_MEDIA_UPLOAD_CONFIG:
                resp.media_uploads = [
                    _decode_media_upload(cval)
                    for cfnum, cwtype, cval in decode_fields(bval)
                    if cfnum == 1 and cwtype == WIRE_BYTES
                ]
    return resp
