"""Unit tests for ByteDance IM protobuf encoder/decoder (verified against tiktok-48-4-2.apk)."""
import json

from tiktokrapi.im_proto import (
    CMD_GET_MESSAGES_BY_USER_COMBO,
    CMD_SEND_MESSAGE,
    decode_fields,
    decode_message_body,
    decode_response_envelope,
    encode_messages_in_conversation_body,
    encode_messages_per_user_combo_body,
    encode_request_envelope,
    encode_send_message_body,
    field_bytes,
    field_map_str_str,
    field_str,
    field_varint,
)


def test_encode_send_message_envelope():
    body = encode_send_message_body(
        conversation_id="0:1:111:222",
        conversation_short_id=9876543210,
        text="hello",
        client_message_id="uuid-123",
    )
    env = encode_request_envelope(
        cmd=CMD_SEND_MESSAGE,
        sequence_id=42,
        body_field_tag=CMD_SEND_MESSAGE,
        body_bytes=body,
        device_id="7000000000000000001",
    )
    top = {fnum: val for fnum, _, val in decode_fields(env)}
    assert top[1] == CMD_SEND_MESSAGE
    assert top[2] == 42
    assert top[9] == b"7000000000000000001"

    req_body = {fnum: val for fnum, _, val in decode_fields(top[8])}
    assert CMD_SEND_MESSAGE in req_body
    send_fields = {fnum: val for fnum, _, val in decode_fields(req_body[CMD_SEND_MESSAGE])}
    assert send_fields[1] == b"0:1:111:222"
    assert send_fields[3] == 9876543210
    assert json.loads(send_fields[4].decode()) == {"text": "hello"}
    assert send_fields[6] == 7
    assert send_fields[8] == b"uuid-123"


def test_encode_combo_inbox_and_conversation_bodies():
    combo = encode_messages_per_user_combo_body(inbox_types=(0, 1), cursor=100, limit=25)
    entries = [val for fnum, _, val in decode_fields(combo) if fnum == 1]
    assert len(entries) == 2
    first = {fnum: val for fnum, _, val in decode_fields(entries[0])}
    assert first == {1: 0, 2: 100, 3: 25}

    conv = encode_messages_in_conversation_body(
        conversation_id="0:1:1:2", conversation_short_id=555, anchor_index=10, limit=20
    )
    conv_fields = {fnum: val for fnum, _, val in decode_fields(conv)}
    assert conv_fields[1] == b"0:1:1:2"
    assert conv_fields[3] == 555
    assert conv_fields[5] == 10
    assert conv_fields[6] == 20


def test_decode_response_envelope_with_combo_inboxes():
    msg_wire = (
        field_str(1, "0:1:111:222")
        + field_varint(2, 1)
        + field_varint(3, 999888777)
        + field_varint(5, 555666)
        + field_varint(6, 7)
        + field_varint(7, 111)
        + field_str(8, '{"text":"yo bro"}')
        + field_map_str_str(9, {"a:client_msg_id": "abc"})
        + field_varint(10, 1798480000)
        + field_str(14, "MS4wLjABAAAA")
    )
    inbox_resp = (
        field_varint(1, 0)
        + field_bytes(2, msg_wire)
        + field_varint(4, 1)
        + field_varint(5, 99999)
        + field_varint(7, 0)
    )
    combo_body = field_bytes(1, inbox_resp)
    resp_body = field_bytes(CMD_GET_MESSAGES_BY_USER_COMBO, combo_body)
    wire = (
        field_varint(1, CMD_GET_MESSAGES_BY_USER_COMBO)
        + field_varint(2, 10001)
        + field_varint(3, 0)
        + field_bytes(6, resp_body)
        + field_str(7, "logid-abc")
    )
    parsed = decode_response_envelope(wire)
    assert parsed.cmd == CMD_GET_MESSAGES_BY_USER_COMBO
    assert parsed.sequence_id == 10001
    assert parsed.status_code == 0
    assert parsed.log_id == "logid-abc"
    assert len(parsed.inboxes) == 1
    assert parsed.inboxes[0].has_more is True
    assert parsed.inboxes[0].next_cursor == 99999
    assert len(parsed.inboxes[0].messages) == 1
    dm = parsed.inboxes[0].messages[0]
    assert dm.conversation_id == "0:1:111:222"
    assert dm.server_message_id == 999888777
    assert dm.sender == 111
    assert dm.text == "yo bro"
    assert dm.ext == {"a:client_msg_id": "abc"}
    assert dm.sec_sender == "MS4wLjABAAAA"
    assert decode_message_body(msg_wire).create_time == 1798480000
