"""Zero-dependency protobuf decoder for TikTok LIVE / Webcast events.

All wire types and field tags verified directly from `tiktok-48-4-2.apk`:
  - `classes11.dex`: `com.bytedance.android.livesdkapi.message._ProtoMessageFetchResult_ProtoDecoder`
  - `classes32.dex`: `_ProtoMessageFetchResult_BaseProtoMessage_ProtoDecoder`,
    `_CommonMessageData_ProtoDecoder`
  - `classes15.dex`: `com.bytedance.android.livesdk.model.message.{_ChatMessage_ProtoDecoder,
    _GiftMessage_ProtoDecoder, _LikeMessage_ProtoDecoder, _MemberMessage_ProtoDecoder,
    _RoomUserSeqMessage_ProtoDecoder, _SocialMessage_ProtoDecoder}`
  - `classes21.dex`: `_ControlMessage_ProtoDecoder`; `classes32.dex`: `_Gift_ProtoDecoder`
  - `classes45.dex`: `com.bytedance.android.live.base.model.user._User_ProtoDecoder`
"""
from __future__ import annotations

import contextlib
import gzip
from dataclasses import dataclass, field
from typing import Any

from .im_proto import (
    WIRE_BYTES,
    WIRE_VARINT,
    decode_fields,
    field_bytes,
    field_str,
    field_varint,
)

# Known Webcast message method identifiers (`tiktok-48-4-2.apk`, `classes11.dex`/`classes21.dex`)
METHOD_CHAT = "WebcastChatMessage"
METHOD_GIFT = "WebcastGiftMessage"
METHOD_LIKE = "WebcastLikeMessage"
METHOD_MEMBER = "WebcastMemberMessage"
METHOD_ROOM_USER_SEQ = "WebcastRoomUserSeqMessage"
METHOD_SOCIAL = "WebcastSocialMessage"
METHOD_CONTROL = "WebcastControlMessage"

# `ControlMessage.action`, as handled by the app's audience screen (`AbsAudienceInteractionFragment`)
CONTROL_PAUSED = 1
CONTROL_RESUMED = 2
CONTROL_ENDED = 3
CONTROL_CLOSED_BY_TIKTOK = 4

# WebSocket PushFrame payload types (verified live + `com.bytedance.common.wschannel.model.Frame`)
FRAME_TYPE_MSG = "msg"
FRAME_TYPE_ACK = "ack"
FRAME_TYPE_HEARTBEAT = "hb"
FRAME_TYPE_ENTER_RESP = "im_enter_room_resp"


EVENT_KINDS = (
    "chat", "gift", "like", "join", "follow", "share", "viewers", "pause", "resume", "end", "other",
)
_SOCIAL_KINDS = {1: "follow", 3: "share"}
_CONTROL_KINDS = {
    CONTROL_PAUSED: "pause",
    CONTROL_RESUMED: "resume",
    CONTROL_ENDED: "end",
    CONTROL_CLOSED_BY_TIKTOK: "end",
}


@dataclass
class WebcastPushFrame:
    """Decoded `com.bytedance.common.wschannel.model.Frame` (`classes11.dex`, tags 1-11).

    Verified against both `tiktok-48-4-2.apk` and live `wss://webcast-ws.tiktok.com` frames.
    """

    seq_id: int = 0
    log_id: int = 0
    service: int = 0
    method: int = 0
    headers: dict[str, str] = field(default_factory=dict)
    payload_encoding: str = ""
    payload_type: str = ""
    payload: bytes = b""
    log_id_new: str = ""
    server_timing: str = ""
    msg_id: str = ""

    @property
    def is_gzip(self) -> bool:
        return (
            self.headers.get("compress_type", "").lower() == "gzip"
            or self.payload[:2] == b"\x1f\x8b"
        )


@dataclass
class WebcastUser:
    """Decoded Webcast `User` (`classes45.dex`, `_User_ProtoDecoder`)."""

    id: int = 0
    id_str: str = ""
    username: str = ""
    nickname: str = ""
    signature: str = ""
    sec_uid: str = ""
    is_verified: bool = False
    is_follower: bool = False
    is_following: bool = False

    @property
    def user_id(self) -> str:
        return self.id_str or (str(self.id) if self.id else "")


@dataclass
class WebcastCommonData:
    """Decoded `CommonMessageData` (`classes32.dex`, `_CommonMessageData_ProtoDecoder`)."""

    method: str = ""
    message_id: int = 0
    room_id: int = 0
    create_time: int = 0
    monitor: int = 0
    show_msg: bool = False
    describe: str = ""
    log_id: str = ""
    from_idc: str = ""
    to_idc: str = ""
    client_send_time: int = 0


@dataclass
class WebcastChatEvent:
    """Decoded `WebcastChatMessage` (`classes15.dex`, `_ChatMessage_ProtoDecoder`)."""

    common: WebcastCommonData = field(default_factory=WebcastCommonData)
    user: WebcastUser | None = None
    content: str = ""
    visible_to_sender: bool = False
    input_type: int = 0
    at_user: WebcastUser | None = None
    content_language: str = ""
    screen_time: int = 0
    mention_user_ids: list[int] = field(default_factory=list)
    mention_users: list[WebcastUser] = field(default_factory=list)


@dataclass
class WebcastGiftEvent:
    """Decoded `WebcastGiftMessage` (`classes15.dex`, `_GiftMessage_ProtoDecoder`)."""

    common: WebcastCommonData = field(default_factory=WebcastCommonData)
    gift_id: int = 0
    fan_ticket_count: int = 0
    group_count: int = 0
    repeat_count: int = 0
    combo_count: int = 0
    from_user: WebcastUser | None = None
    to_user: WebcastUser | None = None
    repeat_end: int = 0
    group_id: int = 0
    room_fan_ticket_count: int = 0
    log_id: str = ""
    send_type: int = 0
    is_first_send_gift: bool = False
    name: str = ""
    diamond_count: int = 0
    combo: bool = False

    @property
    def is_final(self) -> bool:
        """Whether this message completes the gift.

        A gift that can be combined (such as a Rose) arrives at least twice: as it is sent, and
        once more when the combo ends. Count only final messages, or it is counted twice.
        """
        return not self.combo or bool(self.repeat_end)

    @property
    def total_diamonds(self) -> int:
        return self.diamond_count * max(self.repeat_count, 1)


@dataclass
class WebcastLikeEvent:
    """Decoded `WebcastLikeMessage` (`classes15.dex`, `_LikeMessage_ProtoDecoder`)."""

    common: WebcastCommonData = field(default_factory=WebcastCommonData)
    count: int = 0
    total: int = 0
    color: int = 0
    user: WebcastUser | None = None
    icon: str = ""
    effect_count: int = 0
    room_message_heat_level: int = 0


@dataclass
class WebcastMemberEvent:
    """Decoded `WebcastMemberMessage` (`classes15.dex`, `_MemberMessage_ProtoDecoder`)."""

    common: WebcastCommonData = field(default_factory=WebcastCommonData)
    user: WebcastUser | None = None
    count: int = 0
    operator: WebcastUser | None = None
    set_to_admin: bool = False
    is_top_user: bool = False
    enter_type: int = 0
    action: int = 0
    action_description: str = ""
    user_id: int = 0


@dataclass
class WebcastRoomUserSeqEvent:
    """Decoded `WebcastRoomUserSeqMessage` (`classes15.dex`, `_RoomUserSeqMessage_ProtoDecoder`)."""

    common: WebcastCommonData = field(default_factory=WebcastCommonData)
    viewer_count: int = 0
    pop_str: str = ""
    popularity: int = 0
    total_user: int = 0
    anonymous: int = 0


@dataclass
class WebcastSocialEvent:
    """Decoded `WebcastSocialMessage` (`classes15.dex`, `_SocialMessage_ProtoDecoder`)."""

    common: WebcastCommonData = field(default_factory=WebcastCommonData)
    user: WebcastUser | None = None
    action: int = 0
    follow_count: int = 0
    share_count: int = 0


@dataclass
class WebcastControlEvent:
    """Decoded `WebcastControlMessage` (`classes21.dex`, `_ControlMessage_ProtoDecoder`)."""

    common: WebcastCommonData = field(default_factory=WebcastCommonData)
    action: int = 0
    tips: str = ""


@dataclass
class LiveEvent:
    """Unified wrapper around a `ProtoMessageFetchResult.BaseProtoMessage` envelope."""

    method: str = ""
    msg_id: int = 0
    msg_type: int = 0
    offset: int = 0
    is_history: bool = False
    payload: bytes = b""
    chat: WebcastChatEvent | None = None
    gift: WebcastGiftEvent | None = None
    like: WebcastLikeEvent | None = None
    member: WebcastMemberEvent | None = None
    room_user_seq: WebcastRoomUserSeqEvent | None = None
    social: WebcastSocialEvent | None = None
    control: WebcastControlEvent | None = None

    @property
    def parsed(self) -> Any:
        return (
            self.chat or self.gift or self.like or self.member
            or self.room_user_seq or self.social or self.control
        )

    @property
    def kind(self) -> str:
        """What happened, as one of `EVENT_KINDS`."""
        if self.chat is not None:
            return "chat"
        if self.gift is not None:
            return "gift"
        if self.like is not None:
            return "like"
        if self.member is not None:
            return "join"
        if self.room_user_seq is not None:
            return "viewers"
        if self.social is not None:
            return _SOCIAL_KINDS.get(self.social.action, "other")
        if self.control is not None:
            return _CONTROL_KINDS.get(self.control.action, "other")
        return "other"

    @property
    def user(self) -> WebcastUser:
        """Who did it; an empty `WebcastUser` when the event has no user."""
        if self.gift is not None:
            return self.gift.from_user or WebcastUser()
        source = self.chat or self.like or self.member or self.social
        return (source.user if source is not None else None) or WebcastUser()

    @property
    def ended(self) -> bool:
        """Whether this event says the LIVE is over."""
        return self.kind == "end"


@dataclass
class WebcastFetchResult:
    """Decoded `ProtoMessageFetchResult` (`classes11.dex`, `_ProtoMessageFetchResult_ProtoDecoder`)."""

    events: list[LiveEvent] = field(default_factory=list)
    cursor: str = ""
    fetch_interval: int = 0
    now: int = 0
    internal_ext: str = ""
    fetch_type: int = 0
    route_params: dict[str, str] = field(default_factory=dict)
    heartbeat_duration: int = 0
    need_ack: bool = False
    push_server: str = ""
    is_first: bool = False
    history_comment_cursor: str = ""
    history_no_more: bool = False


def _decode_str_map_entry(buf: bytes) -> tuple[str, str] | None:
    k, v = "", ""
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            k = val.decode("utf-8", "replace")
        elif fnum == 2 and wtype == WIRE_BYTES:
            v = val.decode("utf-8", "replace")
    return (k, v) if k else None


def decode_webcast_user(buf: bytes) -> WebcastUser:
    """Decode `com.bytedance.android.live.base.model.user.User` (`classes45.dex`)."""
    user = WebcastUser()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_VARINT:
            user.id = int(val)
        elif fnum == 3 and wtype == WIRE_BYTES:
            user.nickname = val.decode("utf-8", "replace")
        elif fnum == 5 and wtype == WIRE_BYTES:
            user.signature = val.decode("utf-8", "replace")
        elif fnum == 12 and wtype == WIRE_VARINT:
            user.is_verified = bool(val)
        elif fnum == 38 and wtype == WIRE_BYTES:
            user.username = val.decode("utf-8", "replace")
        elif fnum == 46 and wtype == WIRE_BYTES:
            user.sec_uid = val.decode("utf-8", "replace")
        elif fnum == 1028 and wtype == WIRE_BYTES:
            user.id_str = val.decode("utf-8", "replace")
        elif fnum == 1029 and wtype == WIRE_VARINT:
            user.is_follower = bool(val)
        elif fnum == 1030 and wtype == WIRE_VARINT:
            user.is_following = bool(val)
    return user


def decode_common_message_data(buf: bytes) -> WebcastCommonData:
    """Decode `CommonMessageData` (`classes32.dex`)."""
    cm = WebcastCommonData()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            cm.method = val.decode("utf-8", "replace")
        elif fnum == 2 and wtype == WIRE_VARINT:
            cm.message_id = int(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            cm.room_id = int(val)
        elif fnum == 4 and wtype == WIRE_VARINT:
            cm.create_time = int(val)
        elif fnum == 5 and wtype == WIRE_VARINT:
            cm.monitor = int(val)
        elif fnum == 6 and wtype == WIRE_VARINT:
            cm.show_msg = bool(val)
        elif fnum == 7 and wtype == WIRE_BYTES:
            cm.describe = val.decode("utf-8", "replace")
        elif fnum == 12 and wtype == WIRE_BYTES:
            cm.log_id = val.decode("utf-8", "replace")
        elif fnum == 15 and wtype == WIRE_BYTES:
            cm.from_idc = val.decode("utf-8", "replace")
        elif fnum == 16 and wtype == WIRE_BYTES:
            cm.to_idc = val.decode("utf-8", "replace")
        elif fnum == 25 and wtype == WIRE_VARINT:
            cm.client_send_time = int(val)
    return cm


def decode_chat_message(buf: bytes) -> WebcastChatEvent:
    """Decode `WebcastChatMessage` (`classes15.dex`)."""
    ev = WebcastChatEvent()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.common = decode_common_message_data(val)
        elif fnum == 2 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.user = decode_webcast_user(val)
        elif fnum == 3 and wtype == WIRE_BYTES:
            ev.content = val.decode("utf-8", "replace")
        elif fnum == 4 and wtype == WIRE_VARINT:
            ev.visible_to_sender = bool(val)
        elif fnum == 11 and wtype == WIRE_VARINT:
            ev.input_type = int(val)
        elif fnum == 12 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.at_user = decode_webcast_user(val)
        elif fnum == 14 and wtype == WIRE_BYTES:
            ev.content_language = val.decode("utf-8", "replace")
        elif fnum == 22 and wtype == WIRE_VARINT:
            ev.screen_time = int(val)
        elif fnum == 27 and wtype == WIRE_VARINT:
            ev.mention_user_ids.append(int(val))
        elif fnum == 28 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.mention_users.append(decode_webcast_user(val))
    return ev


def decode_gift_message(buf: bytes) -> WebcastGiftEvent:
    """Decode `WebcastGiftMessage` (`classes15.dex`)."""
    ev = WebcastGiftEvent()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.common = decode_common_message_data(val)
        elif fnum == 2 and wtype == WIRE_VARINT:
            ev.gift_id = int(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            ev.fan_ticket_count = int(val)
        elif fnum == 4 and wtype == WIRE_VARINT:
            ev.group_count = int(val)
        elif fnum == 5 and wtype == WIRE_VARINT:
            ev.repeat_count = int(val)
        elif fnum == 6 and wtype == WIRE_VARINT:
            ev.combo_count = int(val)
        elif fnum == 7 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.from_user = decode_webcast_user(val)
        elif fnum == 8 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.to_user = decode_webcast_user(val)
        elif fnum == 9 and wtype == WIRE_VARINT:
            ev.repeat_end = int(val)
        elif fnum == 11 and wtype == WIRE_VARINT:
            ev.group_id = int(val)
        elif fnum == 13 and wtype == WIRE_VARINT:
            ev.room_fan_ticket_count = int(val)
        elif fnum == 15 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                for gnum, gtype, gval in decode_fields(val):
                    if gnum == 10 and gtype == WIRE_VARINT:
                        ev.combo = bool(gval)
                    elif gnum == 12 and gtype == WIRE_VARINT:
                        ev.diamond_count = int(gval)
                    elif gnum == 16 and gtype == WIRE_BYTES:
                        ev.name = gval.decode("utf-8", "replace")
        elif fnum == 16 and wtype == WIRE_BYTES:
            ev.log_id = val.decode("utf-8", "replace")
        elif fnum == 17 and wtype == WIRE_VARINT:
            ev.send_type = int(val)
        elif fnum == 25 and wtype == WIRE_VARINT:
            ev.is_first_send_gift = bool(val)
    return ev


def decode_like_message(buf: bytes) -> WebcastLikeEvent:
    """Decode `WebcastLikeMessage` (`classes15.dex`)."""
    ev = WebcastLikeEvent()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.common = decode_common_message_data(val)
        elif fnum == 2 and wtype == WIRE_VARINT:
            ev.count = int(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            ev.total = int(val)
        elif fnum == 4 and wtype == WIRE_VARINT:
            ev.color = int(val)
        elif fnum == 5 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.user = decode_webcast_user(val)
        elif fnum == 6 and wtype == WIRE_BYTES:
            ev.icon = val.decode("utf-8", "replace")
        elif fnum == 9 and wtype == WIRE_VARINT:
            ev.effect_count = int(val)
        elif fnum == 12 and wtype == WIRE_VARINT:
            ev.room_message_heat_level = int(val)
    return ev


def decode_member_message(buf: bytes) -> WebcastMemberEvent:
    """Decode `WebcastMemberMessage` (`classes15.dex`)."""
    ev = WebcastMemberEvent()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.common = decode_common_message_data(val)
        elif fnum == 2 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.user = decode_webcast_user(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            ev.count = int(val)
        elif fnum == 4 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.operator = decode_webcast_user(val)
        elif fnum == 5 and wtype == WIRE_VARINT:
            ev.set_to_admin = bool(val)
        elif fnum == 6 and wtype == WIRE_VARINT:
            ev.is_top_user = bool(val)
        elif fnum == 9 and wtype == WIRE_VARINT:
            ev.enter_type = int(val)
        elif fnum == 10 and wtype == WIRE_VARINT:
            ev.action = int(val)
        elif fnum == 11 and wtype == WIRE_BYTES:
            ev.action_description = val.decode("utf-8", "replace")
        elif fnum == 12 and wtype == WIRE_VARINT:
            ev.user_id = int(val)
    return ev


def decode_room_user_seq_message(buf: bytes) -> WebcastRoomUserSeqEvent:
    """Decode `WebcastRoomUserSeqMessage` (`classes15.dex`)."""
    ev = WebcastRoomUserSeqEvent()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.common = decode_common_message_data(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            ev.viewer_count = int(val)
        elif fnum == 4 and wtype == WIRE_BYTES:
            ev.pop_str = val.decode("utf-8", "replace")
        elif fnum == 6 and wtype == WIRE_VARINT:
            ev.popularity = int(val)
        elif fnum == 7 and wtype == WIRE_VARINT:
            ev.total_user = int(val)
        elif fnum == 8 and wtype == WIRE_VARINT:
            ev.anonymous = int(val)
    return ev


def decode_social_message(buf: bytes) -> WebcastSocialEvent:
    """Decode `WebcastSocialMessage`: someone followed the creator or shared the LIVE."""
    ev = WebcastSocialEvent()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.common = decode_common_message_data(val)
        elif fnum == 2 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.user = decode_webcast_user(val)
        elif fnum == 4 and wtype == WIRE_VARINT:
            ev.action = int(val)
        elif fnum == 6 and wtype == WIRE_VARINT:
            ev.follow_count = int(val)
        elif fnum == 8 and wtype == WIRE_VARINT:
            ev.share_count = int(val)
    return ev


def decode_control_message(buf: bytes) -> WebcastControlEvent:
    """Decode `WebcastControlMessage`: the LIVE was paused, resumed, or ended."""
    ev = WebcastControlEvent()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                ev.common = decode_common_message_data(val)
        elif fnum == 2 and wtype == WIRE_VARINT:
            ev.action = int(val)
        elif fnum == 3 and wtype == WIRE_BYTES:
            ev.tips = val.decode("utf-8", "replace")
    return ev


def decode_base_proto_message(buf: bytes) -> LiveEvent:
    """Decode `ProtoMessageFetchResult.BaseProtoMessage` and dispatch known payload decoders."""
    ev = LiveEvent()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            ev.method = val.decode("utf-8", "replace")
        elif fnum == 2 and wtype == WIRE_BYTES:
            ev.payload = val
        elif fnum == 3 and wtype == WIRE_VARINT:
            ev.msg_id = int(val)
        elif fnum == 4 and wtype == WIRE_VARINT:
            ev.msg_type = int(val)
        elif fnum == 5 and wtype == WIRE_VARINT:
            ev.offset = int(val)
        elif fnum == 6 and wtype == WIRE_VARINT:
            ev.is_history = bool(val)

    if ev.payload:
        with contextlib.suppress(Exception):
            if ev.method == METHOD_CHAT:
                ev.chat = decode_chat_message(ev.payload)
            elif ev.method == METHOD_GIFT:
                ev.gift = decode_gift_message(ev.payload)
            elif ev.method == METHOD_LIKE:
                ev.like = decode_like_message(ev.payload)
            elif ev.method == METHOD_MEMBER:
                ev.member = decode_member_message(ev.payload)
            elif ev.method == METHOD_ROOM_USER_SEQ:
                ev.room_user_seq = decode_room_user_seq_message(ev.payload)
            elif ev.method == METHOD_SOCIAL:
                ev.social = decode_social_message(ev.payload)
            elif ev.method == METHOD_CONTROL:
                ev.control = decode_control_message(ev.payload)
    return ev


def decode_webcast_fetch_result(buf: bytes) -> WebcastFetchResult:
    """Decode `ProtoMessageFetchResult` protobuf response from `/webcast/im/fetch/`."""
    res = WebcastFetchResult()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_BYTES:
            with contextlib.suppress(Exception):
                res.events.append(decode_base_proto_message(val))
        elif fnum == 2 and wtype == WIRE_BYTES:
            res.cursor = val.decode("utf-8", "replace")
        elif fnum == 3 and wtype == WIRE_VARINT:
            res.fetch_interval = int(val)
        elif fnum == 4 and wtype == WIRE_VARINT:
            res.now = int(val)
        elif fnum == 5 and wtype == WIRE_BYTES:
            res.internal_ext = val.decode("utf-8", "replace")
        elif fnum == 6 and wtype == WIRE_VARINT:
            res.fetch_type = int(val)
        elif fnum == 7 and wtype == WIRE_BYTES:
            entry = _decode_str_map_entry(val)
            if entry:
                res.route_params[entry[0]] = entry[1]
        elif fnum == 8 and wtype == WIRE_VARINT:
            res.heartbeat_duration = int(val)
        elif fnum == 9 and wtype == WIRE_VARINT:
            res.need_ack = bool(val)
        elif fnum == 10 and wtype == WIRE_BYTES:
            res.push_server = val.decode("utf-8", "replace")
        elif fnum == 11 and wtype == WIRE_VARINT:
            res.is_first = bool(val)
        elif fnum == 12 and wtype == WIRE_BYTES:
            res.history_comment_cursor = val.decode("utf-8", "replace")
        elif fnum == 13 and wtype == WIRE_VARINT:
            res.history_no_more = bool(val)
    return res


def decode_push_frame(buf: bytes) -> WebcastPushFrame:
    """Decode a binary WebSocket `Frame` (`com.bytedance.common.wschannel.model.Frame`)."""
    frame = WebcastPushFrame()
    for fnum, wtype, val in decode_fields(buf):
        if fnum == 1 and wtype == WIRE_VARINT:
            frame.seq_id = int(val)
        elif fnum == 2 and wtype == WIRE_VARINT:
            frame.log_id = int(val)
        elif fnum == 3 and wtype == WIRE_VARINT:
            frame.service = int(val)
        elif fnum == 4 and wtype == WIRE_VARINT:
            frame.method = int(val)
        elif fnum == 5 and wtype == WIRE_BYTES:
            entry = _decode_str_map_entry(val)
            if entry:
                frame.headers[entry[0]] = entry[1]
        elif fnum == 6 and wtype == WIRE_BYTES:
            frame.payload_encoding = val.decode("utf-8", "replace")
        elif fnum == 7 and wtype == WIRE_BYTES:
            frame.payload_type = val.decode("utf-8", "replace")
        elif fnum == 8 and wtype == WIRE_BYTES:
            frame.payload = val
        elif fnum == 9 and wtype == WIRE_BYTES:
            frame.log_id_new = val.decode("utf-8", "replace")
        elif fnum == 10 and wtype == WIRE_BYTES:
            frame.server_timing = val.decode("utf-8", "replace")
        elif fnum == 11 and wtype == WIRE_BYTES:
            frame.msg_id = val.decode("utf-8", "replace")
    return frame


def encode_push_frame(
    *,
    seq_id: int = 0,
    log_id: int = 0,
    service: int = 0,
    method: int = 0,
    headers: dict[str, str] | None = None,
    payload_encoding: str = "",
    payload_type: str = "",
    payload: bytes = b"",
) -> bytes:
    """Encode a binary WebSocket `Frame` (`com.bytedance.common.wschannel.model.Frame`)."""
    parts: list[bytes] = []
    if seq_id:
        parts.append(field_varint(1, seq_id))
    if log_id:
        parts.append(field_varint(2, log_id))
    if service:
        parts.append(field_varint(3, service))
    if method:
        parts.append(field_varint(4, method))
    if headers:
        for k, v in headers.items():
            parts.append(field_bytes(5, field_str(1, k) + field_str(2, v)))
    if payload_encoding:
        parts.append(field_str(6, payload_encoding))
    if payload_type:
        parts.append(field_str(7, payload_type))
    if payload:
        parts.append(field_bytes(8, payload))
    return b"".join(parts)


def encode_ack_frame(log_id: int, internal_ext: str) -> bytes:
    """Encode a WebSocket `ack` frame acknowledging a received `msg` PushFrame."""
    return encode_push_frame(
        log_id=log_id,
        payload_type=FRAME_TYPE_ACK,
        payload=internal_ext.encode("utf-8") if internal_ext else b"",
    )


def encode_heartbeat_frame() -> bytes:
    """Encode a WebSocket `hb` heartbeat keepalive frame."""
    return encode_push_frame(payload_type=FRAME_TYPE_HEARTBEAT)


def decode_push_frame_payload(frame: WebcastPushFrame) -> WebcastFetchResult | None:
    """Decompress (when gzipped) and decode the `ProtoMessageFetchResult` inside a `msg` PushFrame."""
    if not frame.payload or frame.payload_type not in (FRAME_TYPE_MSG, FRAME_TYPE_ENTER_RESP):
        return None
    raw = frame.payload
    if frame.is_gzip:
        try:
            raw = gzip.decompress(raw)
        except Exception:
            return None
    try:
        return decode_webcast_fetch_result(raw)
    except Exception:
        return None
