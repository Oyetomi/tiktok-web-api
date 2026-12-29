"""Tests for APK-verified IM protobuf codecs, Webcast LIVE protobuf/APIs,
repost fallback/upvote endpoints, notification counts, services, async client, and CLI.
"""
from __future__ import annotations

import asyncio
import gzip
import json
from dataclasses import dataclass
from typing import Any
from unittest.mock import MagicMock, patch

from tiktokrapi import (
    AsyncClient,
    Client,
    exceptions,
)
from tiktokrapi.cli import main as cli_main
from tiktokrapi.endpoints import live as ep_live
from tiktokrapi.extractors import extract_live_gifts, extract_video
from tiktokrapi.im_proto import (
    CMD_CREATE_CONVERSATION_V2,
    CMD_GET_CONVERSATION_INFO_V2,
    CMD_GET_USER_CONVERSATION_LIST,
    CMD_MESSAGES_IN_CONVERSATION,
    CMD_MODIFY_MESSAGE_PROPERTY,
    CMD_RECALL_MESSAGE,
    CMD_SEND_INPUT_STATUS,
    CMD_SEND_MESSAGE,
    CONV_TYPE_GROUP,
    CONV_TYPE_ONE_TO_ONE,
    FILTER_REASON_KEYWORD,
    INBOX_CATEGORY_NORMAL,
    INPUT_STATUS_CLEAR,
    INPUT_STATUS_TYPING,
    MODIFY_PROPERTY_SUCCESS,
    PROP_OP_REMOVE,
    REACTION_TYPE_EMOJI,
    SORT_ACTIVE_TIME,
    WIRE_BYTES,
    WIRE_VARINT,
    decode_fields,
    decode_response_envelope,
    encode_create_conversation_v2_body,
    encode_delete_conversation_body,
    encode_delete_message_body,
    encode_get_conversation_info_v2_body,
    encode_get_user_conversation_list_body,
    encode_mark_conversation_read_body,
    encode_modify_message_property_body,
    encode_recall_message_body,
    encode_send_input_status_body,
    field_bool,
    field_bytes,
    field_map_str_str,
    field_str,
    field_varint,
)
from tiktokrapi.webcast_proto import (
    FRAME_TYPE_ACK,
    FRAME_TYPE_HEARTBEAT,
    FRAME_TYPE_MSG,
    METHOD_CHAT,
    METHOD_GIFT,
    METHOD_LIKE,
    METHOD_MEMBER,
    METHOD_ROOM_USER_SEQ,
    decode_push_frame,
    decode_push_frame_payload,
    decode_webcast_fetch_result,
    encode_ack_frame,
    encode_heartbeat_frame,
    encode_push_frame,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _wrap_im_response(cmd: int, body_tag: int, body_bytes: bytes, status: int = 0) -> bytes:
    resp_body = field_bytes(body_tag, body_bytes)
    return b"".join([
        field_varint(1, cmd),
        field_varint(2, 42),
        field_varint(3, status),
        field_str(4, "OK" if status == 0 else "ERR"),
        field_varint(5, 0),
        field_bytes(6, resp_body),
        field_str(7, "log-123"),
    ])


def _sample_conv_info_bytes() -> bytes:
    core = b"".join([
        field_str(1, "0:1:100:200"),
        field_varint(2, 9991),
        field_varint(3, CONV_TYPE_ONE_TO_ONE),
        field_varint(4, 7),
        field_str(5, "Test Chat"),
        field_str(6, "Desc"),
        field_str(7, "https://cdn/icon.png"),
        field_varint(8, 0),
        field_str(9, "Notice"),
        field_map_str_str(11, {"k": "v"}),
        field_varint(12, 100),
        field_str(13, "sec_owner_1"),
        field_varint(17, 100),
    ])
    return b"".join([
        field_str(1, "0:1:100:200"),
        field_varint(2, 9991),
        field_varint(3, CONV_TYPE_ONE_TO_ONE),
        field_str(4, "ticket-abc"),
        field_varint(7, 2),
        field_bool(8, True),
        field_varint(9, 0),
        field_varint(10, 3),
        field_varint(11, 3),
        field_varint(12, 55),
        field_varint(13, 66),
        field_bytes(50, core),
    ])


def _sample_message_body_bytes(text: str = "hello", msg_id: int = 777) -> bytes:
    return b"".join([
        field_str(1, "0:1:100:200"),
        field_varint(2, 1),
        field_varint(3, msg_id),
        field_varint(4, 10),
        field_varint(5, 9991),
        field_varint(6, 7),
        field_varint(7, 100),
        field_str(8, json.dumps({"text": text})),
        field_varint(10, 1735000000),
        field_str(14, "sec_100"),
    ])


def _sample_webcast_user(uid: int = 123, username: str = "alice", nick: str = "Alice") -> bytes:
    return b"".join([
        field_varint(1, uid),
        field_str(3, nick),
        field_str(5, "bio"),
        field_bool(12, True),
        field_str(38, username),
        field_str(46, "MS4wLjAB_alice"),
        field_str(1028, str(uid)),
        field_bool(1029, True),
        field_bool(1030, False),
    ])


def _sample_webcast_common(method: str, room_id: int = 555, msg_id: int = 9001) -> bytes:
    return b"".join([
        field_str(1, method),
        field_varint(2, msg_id),
        field_varint(3, room_id),
        field_varint(4, 1735000100),
        field_bool(6, True),
        field_str(7, "desc"),
        field_str(12, "webcast-log-1"),
    ])


@dataclass
class _FakeRawResp:
    status_code: int = 200
    content: bytes = b""
    text: str = ""

    def json(self) -> Any:
        return json.loads(self.text or self.content.decode("utf-8"))


class _DummySigner:
    ua = "Mozilla/5.0"

    def sign(self, url: str, body: str = "") -> str:
        return url

    def close(self) -> None:
        pass


# ---------------------------------------------------------------------------
# 1. ByteDance IM Protobuf Codec Tests
# ---------------------------------------------------------------------------


def test_im_send_message_response_body_decode():
    body = b"".join([
        field_varint(1, 88881),
        field_str(2, "ok-extra"),
        field_varint(3, 0),
        field_str(4, "cli-uuid-1"),
        field_varint(5, 0),
        field_str(6, ""),
        field_str(7, "filtered"),
        field_bool(8, True),
        field_str(9, "new-ticket-xyz"),
        field_bytes(10, _sample_conv_info_bytes()),
        field_varint(12, INBOX_CATEGORY_NORMAL),
        field_varint(13, FILTER_REASON_KEYWORD),
    ])
    resp = decode_response_envelope(_wrap_im_response(CMD_SEND_MESSAGE, CMD_SEND_MESSAGE, body))
    assert resp.status_code == 0
    assert resp.send_result is not None
    sr = resp.send_result
    assert sr.server_message_id == 88881
    assert sr.client_message_id == "cli-uuid-1"
    assert sr.is_async_send is True
    assert sr.new_ticket == "new-ticket-xyz"
    assert sr.inbox_page_category == INBOX_CATEGORY_NORMAL
    assert sr.filter_reason == FILTER_REASON_KEYWORD
    assert sr.conversation is not None
    assert sr.conversation.conversation_id == "0:1:100:200"
    assert sr.conversation.core_info is not None
    assert sr.conversation.core_info.name == "Test Chat"


def test_im_messages_in_conversation_response_body_decode():
    body = b"".join([
        field_bytes(1, _sample_message_body_bytes("first", 101)),
        field_bytes(4, _sample_message_body_bytes("second-pb", 102)),
        field_varint(2, 5555),
        field_bool(3, True),
    ])
    resp = decode_response_envelope(
        _wrap_im_response(CMD_MESSAGES_IN_CONVERSATION, CMD_MESSAGES_IN_CONVERSATION, body)
    )
    assert resp.conversation_messages is not None
    page = resp.conversation_messages
    assert [m.text for m in page.messages] == ["first", "second-pb"]
    assert [m.server_message_id for m in page.messages] == [101, 102]
    assert page.next_cursor == 5555
    assert page.has_more is True
    assert len(page.messages_pb) == 1


def test_im_conversation_list_and_create_and_info_and_actions_roundtrip():
    # Encode checks for all newly added request builders
    f_list = {f: v for f, _, v in decode_fields(
        encode_get_user_conversation_list_body(sort_type=SORT_ACTIVE_TIME, cursor=10, con_type=1, limit=25)
    )}
    assert f_list == {1: SORT_ACTIVE_TIME, 2: 10, 3: 1, 4: 25}

    f_create = decode_fields(
        encode_create_conversation_v2_body(
            participants=[111, 222], conversation_type=CONV_TYPE_GROUP, name="Crew"
        )
    )
    assert (1, WIRE_VARINT, CONV_TYPE_GROUP) in f_create
    assert (2, WIRE_VARINT, 111) in f_create
    assert (2, WIRE_VARINT, 222) in f_create
    assert (6, WIRE_BYTES, b"Crew") in f_create

    f_info = {f: v for f, _, v in decode_fields(
        encode_get_conversation_info_v2_body(conversation_id="c1", conversation_short_id=55)
    )}
    assert f_info[1] == b"c1" and f_info[2] == 55 and f_info[3] == 1

    f_mark = {f: v for f, _, v in decode_fields(
        encode_mark_conversation_read_body(
            conversation_id="c1", conversation_short_id=55, read_message_index=12, server_message_id=900
        )
    )}
    assert f_mark[4] == 12 and f_mark[10] == 900

    f_del_conv = {f: v for f, _, v in decode_fields(
        encode_delete_conversation_body(conversation_id="c1", conversation_short_id=55, last_message_index=99)
    )}
    assert f_del_conv[1] == b"c1" and f_del_conv[4] == 99

    f_del_msg = {f: v for f, _, v in decode_fields(
        encode_delete_message_body(conversation_id="c1", conversation_short_id=55, message_id=777)
    )}
    assert f_del_msg[4] == 777

    f_recall = {f: v for f, _, v in decode_fields(
        encode_recall_message_body(conversation_id="c1", conversation_short_id=55, server_message_id=777, inbox_type=1)
    )}
    assert f_recall[4] == 777 and f_recall[5] == 1

    f_react = decode_fields(
        encode_modify_message_property_body(
            conversation_id="c1",
            conversation_short_id=55,
            server_message_id=777,
            key="❤️",
            operation=PROP_OP_REMOVE,
            reaction_type=REACTION_TYPE_EMOJI,
            ticket="tk",
        )
    )
    prop_body_raw = next(v for f, w, v in f_react if f == 1 and w == WIRE_BYTES)
    prop_fields = decode_fields(prop_body_raw)
    content_raw = next(v for f, w, v in prop_fields if f == 6 and w == WIRE_BYTES)
    content_map = {f: v for f, _, v in decode_fields(content_raw)}
    assert content_map[1] == PROP_OP_REMOVE
    assert content_map[2] == "❤️".encode()
    assert content_map[5] == REACTION_TYPE_EMOJI

    f_typing = {f: v for f, _, v in decode_fields(
        encode_send_input_status_body(conversation_id="c1", conversation_short_id=55, status=INPUT_STATUS_TYPING)
    )}
    assert f_typing[4] == INPUT_STATUS_TYPING
    f_clear = {f: v for f, _, v in decode_fields(
        encode_send_input_status_body(conversation_id="c1", conversation_short_id=55, status=INPUT_STATUS_CLEAR)
    )}
    assert f_clear[4] == INPUT_STATUS_CLEAR

    # Decode response bodies for 2006, 608, 609, 702, 705
    r_list = decode_response_envelope(
        _wrap_im_response(
            CMD_GET_USER_CONVERSATION_LIST,
            CMD_GET_USER_CONVERSATION_LIST,
            field_bytes(1, _sample_conv_info_bytes()) + field_bool(2, True) + field_varint(3, 1234),
        )
    )
    assert r_list.conversation_list is not None
    assert len(r_list.conversation_list.conversations) == 1
    assert r_list.conversation_list.has_more is True
    assert r_list.conversation_list.next_cursor == 1234

    r_info = decode_response_envelope(
        _wrap_im_response(
            CMD_GET_CONVERSATION_INFO_V2,
            CMD_GET_CONVERSATION_INFO_V2,
            field_bytes(1, _sample_conv_info_bytes()),
        )
    )
    assert r_info.conversation_info is not None
    assert r_info.conversation_info.ticket == "ticket-abc"

    r_create = decode_response_envelope(
        _wrap_im_response(
            CMD_CREATE_CONVERSATION_V2,
            CMD_CREATE_CONVERSATION_V2,
            field_bytes(1, _sample_conv_info_bytes()) + field_varint(5, 0) + field_bool(6, True),
        )
    )
    assert r_create.create_conversation is not None
    assert r_create.create_conversation.is_existed is True
    assert r_create.create_conversation.conversation is not None

    r_recall = decode_response_envelope(
        _wrap_im_response(CMD_RECALL_MESSAGE, CMD_RECALL_MESSAGE, field_varint(1, 2))
    )
    assert r_recall.recall_result is not None
    assert r_recall.recall_result.recall_mode == 2

    r_prop = decode_response_envelope(
        _wrap_im_response(
            CMD_MODIFY_MESSAGE_PROPERTY,
            CMD_MODIFY_MESSAGE_PROPERTY,
            field_varint(1, MODIFY_PROPERTY_SUCCESS) + field_varint(2, 9),
        )
    )
    assert r_prop.modify_property is not None
    assert r_prop.modify_property.status == MODIFY_PROPERTY_SUCCESS
    assert r_prop.modify_property.version == 9


# ---------------------------------------------------------------------------
# 2. Webcast LIVE Protobuf Decoder Tests
# ---------------------------------------------------------------------------


def test_webcast_proto_decode_all_event_types():
    chat_payload = b"".join([
        field_bytes(1, _sample_webcast_common(METHOD_CHAT, room_id=7001, msg_id=1)),
        field_bytes(2, _sample_webcast_user(42, "chatter", "Chatter")),
        field_str(3, "yo chat!"),
        field_str(14, "en"),
        field_varint(27, 999),
    ])
    gift_payload = b"".join([
        field_bytes(1, _sample_webcast_common(METHOD_GIFT, room_id=7001, msg_id=2)),
        field_varint(2, 5655),
        field_varint(3, 100),
        field_varint(5, 3),
        field_varint(6, 3),
        field_bytes(7, _sample_webcast_user(55, "gifter", "Gifter")),
        field_varint(9, 1),
        field_bool(25, True),
    ])
    like_payload = b"".join([
        field_bytes(1, _sample_webcast_common(METHOD_LIKE, room_id=7001, msg_id=3)),
        field_varint(2, 15),
        field_varint(3, 1200),
        field_bytes(5, _sample_webcast_user(66, "liker", "Liker")),
    ])
    member_payload = b"".join([
        field_bytes(1, _sample_webcast_common(METHOD_MEMBER, room_id=7001, msg_id=4)),
        field_bytes(2, _sample_webcast_user(77, "joiner", "Joiner")),
        field_varint(3, 250),
        field_varint(10, 1),
        field_str(11, "joined"),
    ])
    seq_payload = b"".join([
        field_bytes(1, _sample_webcast_common(METHOD_ROOM_USER_SEQ, room_id=7001, msg_id=5)),
        field_varint(3, 345),
        field_str(4, "345"),
        field_varint(6, 9999),
        field_varint(7, 1200),
    ])

    def _wrap_base(method: str, payload: bytes, mid: int) -> bytes:
        return b"".join([
            field_str(1, method),
            field_bytes(2, payload),
            field_varint(3, mid),
            field_varint(4, 1),
        ])

    fetch_buf = b"".join([
        field_bytes(1, _wrap_base(METHOD_CHAT, chat_payload, 1)),
        field_bytes(1, _wrap_base(METHOD_GIFT, gift_payload, 2)),
        field_bytes(1, _wrap_base(METHOD_LIKE, like_payload, 3)),
        field_bytes(1, _wrap_base(METHOD_MEMBER, member_payload, 4)),
        field_bytes(1, _wrap_base(METHOD_ROOM_USER_SEQ, seq_payload, 5)),
        field_str(2, "cur_next_1"),
        field_varint(3, 1500),
        field_varint(4, 1735000999),
        field_str(5, "ext_abc"),
        field_varint(6, 2),
        field_map_str_str(7, {"imprp": "xyz"}),
        field_varint(8, 10000),
        field_bool(9, True),
        field_str(10, "wss://webcast-ws.tiktok.com/webcast/im/push/v2/"),
    ])

    res = decode_webcast_fetch_result(fetch_buf)
    assert res.cursor == "cur_next_1"
    assert res.fetch_interval == 1500
    assert res.internal_ext == "ext_abc"
    assert res.route_params == {"imprp": "xyz"}
    assert res.need_ack is True
    assert res.push_server.startswith("wss://")
    assert len(res.events) == 5

    ev_chat, ev_gift, ev_like, ev_member, ev_seq = res.events
    assert ev_chat.chat is not None
    assert ev_chat.chat.content == "yo chat!"
    assert ev_chat.chat.user is not None and ev_chat.chat.user.username == "chatter"
    assert ev_chat.chat.mention_user_ids == [999]

    assert ev_gift.gift is not None
    assert ev_gift.gift.gift_id == 5655
    assert ev_gift.gift.repeat_count == 3
    assert ev_gift.gift.is_first_send_gift is True
    assert ev_gift.gift.from_user is not None and ev_gift.gift.from_user.username == "gifter"

    assert ev_like.like is not None
    assert ev_like.like.count == 15 and ev_like.like.total == 1200

    assert ev_member.member is not None
    assert ev_member.member.action_description == "joined" and ev_member.member.count == 250

    assert ev_seq.room_user_seq is not None
    assert ev_seq.room_user_seq.viewer_count == 345 and ev_seq.room_user_seq.popularity == 9999


# ---------------------------------------------------------------------------
# 3. Mobile Aweme Extractor & LiveGift Extractor
# ---------------------------------------------------------------------------


def test_extract_video_mobile_aweme_format():
    raw_aweme = {
        "aweme_id": "7461671220312935686",
        "desc": "Mobile repost item #demo",
        "create_time": 1737305721,
        "statistics": {
            "digg_count": 1000,
            "comment_count": 200,
            "play_count": 50000,
            "share_count": 50,
            "collect_count": 90,
        },
        "author": {
            "uid": "6718175462088262661",
            "unique_id": "creator_one",
            "nickname": "Creator One",
            "sec_uid": "MS4wLjAB_creator",
            "avatar_thumb": {"url_list": ["https://cdn/av.webp"]},
        },
        "video": {
            "width": 1080,
            "height": 1920,
            "duration": 15000,
            "play_addr": {"url_list": ["https://cdn/play1.mp4"]},
            "cover": {"url_list": ["https://cdn/cover.jpg"]},
            "bit_rate": [{"play_addr": {"url_list": ["https://cdn/br1.mp4"]}}],
        },
        "music": {
            "id_str": "7461671375703853830",
            "title": "original sound",
            "author": "Creator One",
            "duration": 15,
            "play_url": {"url_list": ["https://cdn/sound.mp3"]},
        },
        "cha_list": [{"cid": "1234", "cha_name": "demo"}],
    }
    v = extract_video(raw_aweme)
    assert v.id == "7461671220312935686"
    assert v.create_time == 1737305721
    assert v.author.id == "6718175462088262661"
    assert v.author.unique_id == "creator_one"
    assert v.author.avatar_thumb == "https://cdn/av.webp"
    assert v.stats is not None and v.stats.play_count == 50000 and v.stats.digg_count == 1000
    assert v.video is not None
    assert v.video.cover == "https://cdn/cover.jpg"
    assert "https://cdn/br1.mp4" in v.video.play_urls
    assert "https://cdn/play1.mp4" in v.video.play_urls
    assert v.music is not None and v.music.play_url == "https://cdn/sound.mp3"
    assert [h.name for h in v.hashtags] == ["demo"]


def test_extract_live_gifts():
    payload = {
        "data": {
            "gifts": [
                {
                    "id": 5655,
                    "name": "Rose",
                    "diamond_count": 1,
                    "describe": "sent Rose",
                    "type": 1,
                    "combo": True,
                    "icon": {"url_list": ["https://cdn/rose.png"]},
                }
            ]
        }
    }
    gifts = extract_live_gifts(payload)
    assert len(gifts) == 1
    assert gifts[0].id == 5655
    assert gifts[0].name == "Rose"
    assert gifts[0].diamond_count == 1
    assert gifts[0].icon_url == "https://cdn/rose.png"


# ---------------------------------------------------------------------------
# 4. Sync & Native Async Client + Service Integration (Mocked Transport)
# ---------------------------------------------------------------------------


def test_sync_client_repost_fallback_and_new_live_and_dm_apis():
    cl = Client(signer=_DummySigner(), warmup=False)
    try:
        calls: list[str] = []

        def fake_execute(spec):
            calls.append(spec.path)
            if spec.path == "/api/user/detail/":
                return {"userInfo": {"user": {"id": "777", "uniqueId": "bob", "secUid": "MS4wLjAB_bob"}}}
            if spec.path == "/api/repost/item_list/":
                raise exceptions.SignatureError("empty 200")
            if spec.path == "/tiktok/v1/upvote/item/list":
                assert spec.params["user_id"] == "777"
                return {
                    "status_code": 0,
                    "has_more": False,
                    "aweme_list": [{"aweme_id": "9001", "desc": "reposted!"}],
                }
            if spec.path == "/tiktok/v1/upvote/list":
                return {
                    "status_code": 0,
                    "cursor": 0,
                    "has_more": False,
                    "upvote_list": [{"user": {"uid": "555", "unique_id": "reposter1"}}],
                }
            if spec.path == "/tiktok/v1/upvote/publish":
                return {"status_code": 0}
            if spec.path == "/tiktok/v1/upvote/delete":
                return {"status_code": 0}
            if spec.path == "/passport/web/account/info/":
                return {"message": "success", "data": {"user_id_str": "42"}}
            if spec.path == "/api/notice/count/":
                return {"status_code": 0, "notice_count": [{"group": 1, "count": 4}]}
            raise AssertionError(f"Unexpected spec: {spec.path}")

        def fake_raw(method, url, **kwargs):
            if "/webcast/room/check_alive/" in url:
                body = json.dumps({"data": [{"room_id_str": "111", "alive": True}, {"room_id_str": "222", "alive": False}]})
                return _FakeRawResp(200, body.encode(), body)
            if "/webcast/room/mget_info/" in url:
                body = json.dumps({"data": {"111": {"id_str": "111", "title": "Gaming", "status": 2, "user_count": 42}}})
                return _FakeRawResp(200, body.encode(), body)
            if "/webcast/gift/list/" in url:
                body = json.dumps({"data": {"gifts": [{"id": 1, "name": "Rose", "diamond_count": 1}]}})
                return _FakeRawResp(200, body.encode(), body)
            if "/webcast/room/chat/" in url:
                body = json.dumps({"status_code": 0, "data": {"msg_id": 99}})
                return _FakeRawResp(200, body.encode(), body)
            if "/v1/conversation/list" in url:
                raw = _wrap_im_response(
                    CMD_GET_USER_CONVERSATION_LIST,
                    CMD_GET_USER_CONVERSATION_LIST,
                    field_bytes(1, _sample_conv_info_bytes()),
                )
                return _FakeRawResp(200, raw, "")
            if "/v1/message/recall" in url:
                raw = _wrap_im_response(CMD_RECALL_MESSAGE, CMD_RECALL_MESSAGE, field_varint(1, 1))
                return _FakeRawResp(200, raw, "")
            if "/v1/message/set_property" in url:
                raw = _wrap_im_response(CMD_MODIFY_MESSAGE_PROPERTY, CMD_MODIFY_MESSAGE_PROPERTY, field_varint(1, 0))
                return _FakeRawResp(200, raw, "")
            if "/v1/client/input_status" in url:
                raw = _wrap_im_response(CMD_SEND_INPUT_STATUS, CMD_SEND_INPUT_STATUS, b"")
                return _FakeRawResp(200, raw, "")
            raise AssertionError(f"Unexpected raw url: {url}")

        with (
            patch.object(cl.http, "execute", side_effect=fake_execute),
            patch.object(cl.http, "raw_request", side_effect=fake_raw),
        ):
            vids, cur, more = cl.user_reposts("@bob")
            assert [v.id for v in vids] == ["9001"]
            assert cur == 1 and more is False

            users, _, _ = cl.video_reposters("9001")
            assert [u.unique_id for u in users] == ["reposter1"]

            assert cl.repost("9001", text="nice", check=True)["status_code"] == 0
            assert cl.unrepost("9001", check=True)["status_code"] == 0
            assert cl.notification_counts()["notice_count"][0]["count"] == 4

            assert cl.live_check_alive(["111", "222"]) == {"111": True, "222": False}
            rooms = cl.live_rooms_info(["111"])
            assert rooms["111"].title == "Gaming" and rooms["111"].is_live
            gifts = cl.live_gift_list("111")
            assert gifts[0].name == "Rose"
            assert cl.live_send_chat("111", "hi", check=True)["status_code"] == 0

            r_conv = cl.direct_conversations()
            assert r_conv.conversation_list is not None
            assert len(r_conv.conversation_list.conversations) == 1
            assert cl.direct_recall_message("c1", conversation_short_id=55, server_message_id=9).status_code == 0
            assert cl.direct_react("c1", conversation_short_id=55, server_message_id=9, key="🔥").status_code == 0
            assert cl.direct_typing("c1", conversation_short_id=55, typing=True).status_code == 0
    finally:
        cl.close()


def test_native_async_client_new_apis():
    async def run() -> None:
        cl = AsyncClient(signer=_DummySigner(), warmup=False)
        try:
            async def fake_execute(spec):
                if spec.path == "/api/notice/count/":
                    return {"status_code": 0, "notice_count": [{"group": 0, "count": 2}]}
                if spec.path == "/tiktok/v1/upvote/item/list":
                    return {"status_code": 0, "has_more": False, "aweme_list": [{"aweme_id": "5001", "desc": "async repost"}]}
                if spec.path == "/tiktok/v1/upvote/list":
                    return {"status_code": 0, "has_more": False, "upvote_list": [{"user": {"uid": "12", "unique_id": "u12"}}]}
                raise AssertionError(spec.path)

            async def fake_raw(method, url, **kwargs):
                if "/webcast/room/check_alive/" in url:
                    body = json.dumps({"data": [{"room_id_str": "888", "alive": True}]})
                    return _FakeRawResp(200, body.encode(), body)
                if "/webcast/gift/list/" in url:
                    body = json.dumps({"data": {"gifts": [{"id": 7, "name": "GG", "diamond_count": 5}]}})
                    return _FakeRawResp(200, body.encode(), body)
                if "/v1/conversation/list" in url:
                    raw = _wrap_im_response(
                        CMD_GET_USER_CONVERSATION_LIST,
                        CMD_GET_USER_CONVERSATION_LIST,
                        field_bytes(1, _sample_conv_info_bytes()),
                    )
                    return _FakeRawResp(200, raw, "")
                raise AssertionError(url)

            with (
                patch.object(cl.http, "execute", side_effect=fake_execute),
                patch.object(cl.http, "raw_request", side_effect=fake_raw),
            ):
                assert (await cl.notification_counts())["notice_count"][0]["count"] == 2
                vids, _, _ = await cl.user_upvotes("12345")
                assert [v.id for v in vids] == ["5001"]
                reposters = [u async for u in cl.iter_video_reposters("5001", amount=5)]
                assert [u.unique_id for u in reposters] == ["u12"]
                assert await cl.live_check_alive("888") == {"888": True}
                assert (await cl.live_gift_list("888"))[0].name == "GG"
                convs = await cl.direct_conversations()
                assert convs.conversation_list is not None
                assert convs.conversation_list.conversations[0].conversation_id == "0:1:100:200"
        finally:
            await cl.close()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 5. CLI Subcommand Tests
# ---------------------------------------------------------------------------


def test_cli_dm_list_live_check_and_notifications_counts(capsys):
    fake_cl = MagicMock()
    fake_cl.__enter__.return_value = fake_cl
    fake_cl.__exit__.return_value = None
    fake_cl.http.is_logged_in = True
    fake_cl.direct_conversations.return_value = decode_response_envelope(
        _wrap_im_response(
            CMD_GET_USER_CONVERSATION_LIST,
            CMD_GET_USER_CONVERSATION_LIST,
            field_bytes(1, _sample_conv_info_bytes()),
        )
    )
    fake_cl.live_check_alive.return_value = {"111": True, "222": False}
    fake_cl.notification_counts.return_value = {
        "status_code": 0,
        "notice_count": [{"group": 1, "count": 4}, {"group": 2, "count": 0}],
    }

    with patch("tiktokrapi.cli._open_client", return_value=fake_cl):
        assert cli_main(["dm", "list", "--json"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["conversations"][0]["conversation_id"] == "0:1:100:200"

        assert cli_main(["live", "--check", "111,222", "--json"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out == {"111": True, "222": False}

        assert cli_main(["notifications", "--counts", "--json"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["notice_count"][0]["count"] == 4


# ---------------------------------------------------------------------------
# 6. WebSocket PushFrame Codec & Sync/Async Live Streaming Tests
# ---------------------------------------------------------------------------


def _build_fetch_payload(
    *,
    chat_text: str,
    msg_id: int,
    cursor: str = "cur_1",
    push_server: str = "wss://webcast-ws.tiktok.com/webcast/im/ws_proxy/ws_reuse_supplement/",
    need_ack: bool = True,
) -> bytes:
    chat_payload = b"".join([
        field_bytes(1, _sample_webcast_common(METHOD_CHAT, room_id=7001, msg_id=msg_id)),
        field_bytes(2, _sample_webcast_user(42, "chatter", "Chatter")),
        field_str(3, chat_text),
    ])
    base_msg = b"".join([
        field_str(1, METHOD_CHAT),
        field_bytes(2, chat_payload),
        field_varint(3, msg_id),
        field_varint(4, 1),
    ])
    return b"".join([
        field_bytes(1, base_msg),
        field_str(2, cursor),
        field_varint(3, 1000),
        field_str(5, "ext_live_1"),
        field_map_str_str(7, {"wrss": "tok_xyz", "imprp": ""}),
        field_varint(8, 10000),
        field_bool(9, need_ack),
        field_str(10, push_server),
    ])


def test_webcast_push_frame_gzip_ack_hb_and_ws_url():
    inner = _build_fetch_payload(chat_text="hello ws!", msg_id=501)
    gz = gzip.compress(inner)
    raw = encode_push_frame(
        seq_id=3,
        log_id=987654321,
        service=8888,
        method=8,
        headers={"compress_type": "gzip", "im_cursor": "cur_1"},
        payload_encoding="pb",
        payload_type=FRAME_TYPE_MSG,
        payload=gz,
    )
    frame = decode_push_frame(raw)
    assert frame.seq_id == 3
    assert frame.log_id == 987654321
    assert frame.service == 8888
    assert frame.method == 8
    assert frame.headers["compress_type"] == "gzip"
    assert frame.is_gzip is True

    decoded = decode_push_frame_payload(frame)
    assert decoded is not None
    assert decoded.need_ack is True
    assert len(decoded.events) == 1
    assert decoded.events[0].chat is not None
    assert decoded.events[0].chat.content == "hello ws!"

    ack = decode_push_frame(encode_ack_frame(987654321, "ext_live_1"))
    assert ack.log_id == 987654321
    assert ack.payload_type == FRAME_TYPE_ACK
    assert ack.payload == b"ext_live_1"

    hb = decode_push_frame(encode_heartbeat_frame())
    assert hb.payload_type == FRAME_TYPE_HEARTBEAT

    ws_url = ep_live.webcast_ws_url(
        push_server="wss://webcast-ws.tiktok.com/webcast/im/ws_proxy/ws_reuse_supplement/",
        room_id="7001",
        cursor="cur_1",
        internal_ext="ext_live_1",
        route_params={"wrss": "tok_xyz"},
        ua="Mozilla/5.0 Chrome/131",
    )
    assert ws_url.startswith("wss://webcast-ws.tiktok.com/webcast/im/ws_proxy/ws_reuse_supplement/?")
    assert "wrss=tok_xyz" in ws_url
    assert "room_id=7001" in ws_url


def test_sync_and_async_stream_live_events_and_cli_watch(capsys):
    init_pb = _build_fetch_payload(chat_text="initial msg", msg_id=101)
    ws_pb = _build_fetch_payload(chat_text="live ws msg", msg_id=102, need_ack=True)
    ws_frame = encode_push_frame(
        seq_id=2,
        log_id=55555,
        headers={"compress_type": "gzip"},
        payload_encoding="pb",
        payload_type=FRAME_TYPE_MSG,
        payload=gzip.compress(ws_pb),
    )

    class _FakeSyncWS:
        def __init__(self) -> None:
            self.sent: list[bytes] = []
            self._frames = [ws_frame]
            self.closed = False

        def recv(self, *, timeout: float | None = None) -> tuple[bytes, int]:
            if self._frames:
                return self._frames.pop(0), 0
            raise RuntimeError("closed")

        def send_binary(self, payload: bytes) -> int:
            self.sent.append(bytes(payload))
            return len(payload)

        def close(self) -> None:
            self.closed = True

    cl = Client(signer=_DummySigner(), warmup=False)
    fake_ws = _FakeSyncWS()
    try:
        with (
            patch.object(cl.http, "raw_request", return_value=_FakeRawResp(200, init_pb, "")),
            patch.object(cl.http, "ws_connect", return_value=fake_ws),
        ):
            events = list(cl.stream_live_events("7001", max_events=2, duration_s=5.0))
        assert [e.chat.content for e in events if e.chat] == ["initial msg", "live ws msg"]
        assert fake_ws.closed is True
        assert len(fake_ws.sent) == 1
        assert decode_push_frame(fake_ws.sent[0]).payload_type == FRAME_TYPE_ACK
    finally:
        cl.close()

    # Native AsyncClient.stream_live_events
    class _FakeAsyncWS:
        def __init__(self) -> None:
            self.sent: list[bytes] = []
            self._frames = [ws_frame]

        async def __aenter__(self) -> _FakeAsyncWS:
            return self

        async def __aexit__(self, *exc: Any) -> None:
            return None

        async def recv(self, *, timeout: float | None = None) -> tuple[bytes, int]:
            if self._frames:
                return self._frames.pop(0), 0
            raise RuntimeError("closed")

        async def send_binary(self, payload: bytes) -> None:
            self.sent.append(bytes(payload))

    async def run_async() -> None:
        acl = AsyncClient(signer=_DummySigner(), warmup=False)
        aws = _FakeAsyncWS()
        try:
            async def fake_raw(*args: Any, **kwargs: Any) -> _FakeRawResp:
                return _FakeRawResp(200, init_pb, "")

            with (
                patch.object(acl.http, "raw_request", side_effect=fake_raw),
                patch.object(acl.http, "ws_connect", return_value=aws),
            ):
                evs = [e async for e in acl.stream_live_events("7001", max_events=2, duration_s=5.0)]
            assert [e.chat.content for e in evs if e.chat] == ["initial msg", "live ws msg"]
            assert len(aws.sent) == 1
            assert decode_push_frame(aws.sent[0]).payload_type == FRAME_TYPE_ACK
        finally:
            await acl.close()

    asyncio.run(run_async())

    # CLI `live --watch` NDJSON test
    fake_cl = MagicMock()
    fake_cl.__enter__.return_value = fake_cl
    fake_cl.__exit__.return_value = None
    fake_cl.stream_live_events.return_value = iter(decode_webcast_fetch_result(init_pb).events)
    with patch("tiktokrapi.cli._open_client", return_value=fake_cl):
        assert cli_main(["live", "--watch", "7001", "--count", "1", "--json"]) == 0
        line = capsys.readouterr().out.strip()
        parsed = json.loads(line)
        assert parsed["method"] == METHOD_CHAT
        assert parsed["chat"]["content"] == "initial msg"
