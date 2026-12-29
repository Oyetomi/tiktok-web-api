"""Sans-I/O endpoint specs and protobuf envelope builders for Direct Messages (IM)."""
from __future__ import annotations

import itertools

from .. import config
from ..im_proto import (
    CMD_CREATE_CONVERSATION_V2,
    CMD_DELETE_CONVERSATION,
    CMD_DELETE_MESSAGE,
    CMD_GET_CONVERSATION_INFO_V2,
    CMD_GET_MESSAGES_BY_USER_COMBO,
    CMD_GET_USER_CONVERSATION_LIST,
    CMD_MARK_CONVERSATION_READ,
    CMD_MESSAGES_IN_CONVERSATION,
    CMD_MODIFY_MESSAGE_PROPERTY,
    CMD_RECALL_MESSAGE,
    CMD_SEND_INPUT_STATUS,
    CMD_SEND_MESSAGE,
    CONV_TYPE_ONE_TO_ONE,
    INPUT_SCENE_UNKNOWN,
    INPUT_STATUS_CLEAR,
    INPUT_STATUS_TYPING,
    PROP_OP_ADD,
    PROP_OP_REMOVE,
    REACTION_TYPE_EMOJI,
    SORT_ACTIVE_TIME,
    encode_create_conversation_v2_body,
    encode_delete_conversation_body,
    encode_delete_message_body,
    encode_get_conversation_info_v2_body,
    encode_get_user_conversation_list_body,
    encode_mark_conversation_read_body,
    encode_messages_in_conversation_body,
    encode_messages_per_user_combo_body,
    encode_modify_message_property_body,
    encode_recall_message_body,
    encode_request_envelope,
    encode_send_input_status_body,
    encode_send_message_body,
)
from . import RequestSpec

_SEQ = itertools.count(10001)

# Verified ByteDance IM HTTP paths (`tiktok-48-4-2.apk`, `classes9.dex`)
IM_PATH_SEND = "/v1/message/send"
IM_PATH_INBOX_COMBO = "/v1/message/get_by_user_combo"
IM_PATH_MESSAGES = "/v1/message/get_by_conversation"
IM_PATH_CONVERSATIONS = "/v1/conversation/list"
IM_PATH_CONVERSATION_INFO = "/v2/conversation/get_info"
IM_PATH_CREATE_CONVERSATION = "/v2/conversation/create"
IM_PATH_MARK_READ = "/v1/conversation/mark_read"
IM_PATH_DELETE_CONVERSATION = "/v1/conversation/delete"
IM_PATH_DELETE_MESSAGE = "/v1/message/delete"
IM_PATH_RECALL_MESSAGE = "/v1/message/recall"
IM_PATH_SET_PROPERTY = "/v1/message/set_property"
IM_PATH_INPUT_STATUS = "/v1/client/input_status"

# These POSTs only read, so they are safe to retry.
IM_READ_PATHS = frozenset({
    IM_PATH_INBOX_COMBO,
    IM_PATH_MESSAGES,
    IM_PATH_CONVERSATIONS,
    IM_PATH_CONVERSATION_INFO,
})


def build_direct_relations(
    *,
    count: int = 30,
    min_time: int = 0,
    max_time: int = 0,
    source: str = "share",
    with_fstatus: int = 1,
) -> RequestSpec:
    return RequestSpec(
        path="/api/im/spotlight/relation/",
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


def build_im_inbox_envelope(
    *,
    device_id: str,
    device_platform: str,
    inbox_types: tuple[int, ...] = (0, 1),
    cursor: int = 0,
    limit: int = 50,
) -> bytes:
    body = encode_messages_per_user_combo_body(
        inbox_types=inbox_types, cursor=cursor, limit=limit
    )
    return encode_request_envelope(
        cmd=CMD_GET_MESSAGES_BY_USER_COMBO,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_GET_MESSAGES_BY_USER_COMBO,
        body_bytes=body,
        device_id=device_id,
        device_platform=device_platform,
    )


def build_im_messages_envelope(
    *,
    device_id: str,
    device_platform: str,
    conversation_id: str,
    conversation_short_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    anchor_index: int = 0,
    limit: int = 50,
) -> bytes:
    body = encode_messages_in_conversation_body(
        conversation_id=conversation_id,
        conversation_short_id=conversation_short_id,
        conversation_type=conversation_type,
        anchor_index=anchor_index,
        limit=limit,
    )
    return encode_request_envelope(
        cmd=CMD_MESSAGES_IN_CONVERSATION,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_MESSAGES_IN_CONVERSATION,
        body_bytes=body,
        device_id=device_id,
        device_platform=device_platform,
    )


def build_im_send_envelope(
    *,
    device_id: str,
    device_platform: str,
    conversation_id: str,
    conversation_short_id: int,
    text: str,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    message_type: int = 7,
    ticket: str = "",
    client_message_id: str | None = None,
) -> bytes:
    body = encode_send_message_body(
        conversation_id=conversation_id,
        conversation_short_id=conversation_short_id,
        text=text,
        conversation_type=conversation_type,
        message_type=message_type,
        ticket=ticket,
        client_message_id=client_message_id,
    )
    return encode_request_envelope(
        cmd=CMD_SEND_MESSAGE,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_SEND_MESSAGE,
        body_bytes=body,
        device_id=device_id,
        device_platform=device_platform,
    )


def build_im_conversations_envelope(
    *,
    device_id: str,
    device_platform: str,
    sort_type: int = SORT_ACTIVE_TIME,
    cursor: int = 0,
    con_type: int | None = None,
    limit: int = 50,
    inbox_type: int = 0,
) -> bytes:
    body = encode_get_user_conversation_list_body(
        sort_type=sort_type,
        cursor=cursor,
        con_type=con_type,
        limit=limit,
    )
    return encode_request_envelope(
        cmd=CMD_GET_USER_CONVERSATION_LIST,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_GET_USER_CONVERSATION_LIST,
        body_bytes=body,
        inbox_type=inbox_type,
        device_id=device_id,
        device_platform=device_platform,
    )


def build_im_conversation_info_envelope(
    *,
    device_id: str,
    device_platform: str,
    conversation_id: str,
    conversation_short_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    inbox_type: int = 0,
) -> bytes:
    body = encode_get_conversation_info_v2_body(
        conversation_id=conversation_id,
        conversation_short_id=conversation_short_id,
        conversation_type=conversation_type,
    )
    return encode_request_envelope(
        cmd=CMD_GET_CONVERSATION_INFO_V2,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_GET_CONVERSATION_INFO_V2,
        body_bytes=body,
        inbox_type=inbox_type,
        device_id=device_id,
        device_platform=device_platform,
    )


def build_im_create_conversation_envelope(
    *,
    device_id: str,
    device_platform: str,
    participants: list[int],
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    persistent: bool = True,
    idempotent_id: str = "",
    name: str = "",
    avatar_uri: str = "",
    description: str = "",
    inbox_type: int = 0,
) -> bytes:
    body = encode_create_conversation_v2_body(
        participants=participants,
        conversation_type=conversation_type,
        persistent=persistent,
        idempotent_id=idempotent_id,
        name=name,
        avatar_uri=avatar_uri,
        description=description,
    )
    return encode_request_envelope(
        cmd=CMD_CREATE_CONVERSATION_V2,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_CREATE_CONVERSATION_V2,
        body_bytes=body,
        inbox_type=inbox_type,
        device_id=device_id,
        device_platform=device_platform,
    )


def build_im_mark_read_envelope(
    *,
    device_id: str,
    device_platform: str,
    conversation_id: str,
    conversation_short_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    read_message_index: int = 0,
    read_message_index_v2: int = 0,
    server_message_id: int = 0,
    ticket: str = "",
    inbox_type: int = 0,
) -> bytes:
    body = encode_mark_conversation_read_body(
        conversation_id=conversation_id,
        conversation_short_id=conversation_short_id,
        conversation_type=conversation_type,
        read_message_index=read_message_index,
        read_message_index_v2=read_message_index_v2,
        server_message_id=server_message_id,
        ticket=ticket,
    )
    return encode_request_envelope(
        cmd=CMD_MARK_CONVERSATION_READ,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_MARK_CONVERSATION_READ,
        body_bytes=body,
        inbox_type=inbox_type,
        device_id=device_id,
        device_platform=device_platform,
    )


def build_im_delete_conversation_envelope(
    *,
    device_id: str,
    device_platform: str,
    conversation_id: str,
    conversation_short_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    last_message_index: int = 0,
    inbox_type: int = 0,
) -> bytes:
    body = encode_delete_conversation_body(
        conversation_id=conversation_id,
        conversation_short_id=conversation_short_id,
        conversation_type=conversation_type,
        last_message_index=last_message_index,
    )
    return encode_request_envelope(
        cmd=CMD_DELETE_CONVERSATION,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_DELETE_CONVERSATION,
        body_bytes=body,
        inbox_type=inbox_type,
        device_id=device_id,
        device_platform=device_platform,
    )


def build_im_delete_message_envelope(
    *,
    device_id: str,
    device_platform: str,
    conversation_id: str,
    conversation_short_id: int,
    message_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    inbox_type: int = 0,
) -> bytes:
    body = encode_delete_message_body(
        conversation_id=conversation_id,
        conversation_short_id=conversation_short_id,
        message_id=message_id,
        conversation_type=conversation_type,
    )
    return encode_request_envelope(
        cmd=CMD_DELETE_MESSAGE,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_DELETE_MESSAGE,
        body_bytes=body,
        inbox_type=inbox_type,
        device_id=device_id,
        device_platform=device_platform,
    )


def build_im_recall_message_envelope(
    *,
    device_id: str,
    device_platform: str,
    conversation_id: str,
    conversation_short_id: int,
    server_message_id: int,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    inbox_type: int = 0,
) -> bytes:
    body = encode_recall_message_body(
        conversation_id=conversation_id,
        conversation_short_id=conversation_short_id,
        server_message_id=server_message_id,
        conversation_type=conversation_type,
        inbox_type=inbox_type,
    )
    return encode_request_envelope(
        cmd=CMD_RECALL_MESSAGE,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_RECALL_MESSAGE,
        body_bytes=body,
        inbox_type=inbox_type,
        device_id=device_id,
        device_platform=device_platform,
    )


def build_im_react_envelope(
    *,
    device_id: str,
    device_platform: str,
    conversation_id: str,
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
) -> bytes:
    body = encode_modify_message_property_body(
        conversation_id=conversation_id,
        conversation_short_id=conversation_short_id,
        server_message_id=server_message_id,
        key=key,
        value=value,
        operation=PROP_OP_REMOVE if remove else PROP_OP_ADD,
        reaction_type=reaction_type,
        idempotent_id=idempotent_id,
        client_message_id=client_message_id,
        conversation_type=conversation_type,
        ticket=ticket,
    )
    return encode_request_envelope(
        cmd=CMD_MODIFY_MESSAGE_PROPERTY,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_MODIFY_MESSAGE_PROPERTY,
        body_bytes=body,
        inbox_type=inbox_type,
        device_id=device_id,
        device_platform=device_platform,
    )


def build_im_typing_envelope(
    *,
    device_id: str,
    device_platform: str,
    conversation_id: str,
    conversation_short_id: int,
    typing: bool = True,
    conversation_type: int = CONV_TYPE_ONE_TO_ONE,
    scene: int = INPUT_SCENE_UNKNOWN,
    stay_time: int = 0,
    inbox_type: int = 0,
) -> bytes:
    body = encode_send_input_status_body(
        conversation_id=conversation_id,
        conversation_short_id=conversation_short_id,
        status=INPUT_STATUS_TYPING if typing else INPUT_STATUS_CLEAR,
        conversation_type=conversation_type,
        scene=scene,
        stay_time=stay_time,
    )
    return encode_request_envelope(
        cmd=CMD_SEND_INPUT_STATUS,
        sequence_id=next(_SEQ),
        body_field_tag=CMD_SEND_INPUT_STATUS,
        body_bytes=body,
        inbox_type=inbox_type,
        device_id=device_id,
        device_platform=device_platform,
    )
