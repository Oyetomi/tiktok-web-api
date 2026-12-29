"""Direct Messages (IM) Client mixin delegating to `ServiceRegistry.direct`.

HTTP paths and protobuf wire tags verified from `tiktok-48-4-2.apk`
(`classes8/9/11/12/13/20/25/41.dex`); `cmd=204` (`direct_inbox`) and `cmd=2006`
(`direct_conversations`) live-verified against `im-api-sg.tiktok.com` (`status=0 OK`).
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from .._direct_engine import DirectEvent
from .._images import image_info
from .._live_engine import LiveReconnect
from ..im_proto import (
    CONV_TYPE_ONE_TO_ONE,
    INPUT_SCENE_UNKNOWN,
    REACTION_TYPE_EMOJI,
    SORT_ACTIVE_TIME,
    IMResponse,
)
from ..live import DirectListener
from ..types import Video
from ._base import _ClientMixinBase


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
        return self._services().direct.relations(
            count=count,
            min_time=min_time,
            max_time=max_time,
            source=source,
            with_fstatus=with_fstatus,
        )

    def _resolve_im_host(self, im_host: str | None) -> str:
        return self._services().direct._im_host(im_host)

    def _post_im_proto(
        self,
        path: str,
        protobuf_body: bytes,
        *,
        im_host: str | None = None,
    ) -> bytes:
        return self._services().direct.post_proto(path, protobuf_body, im_host=im_host)

    def direct_inbox_raw(
        self,
        protobuf_body: bytes,
        *,
        im_host: str | None = None,
    ) -> bytes:
        """Send a raw protobuf request to `/v1/message/get_by_user_combo` and return raw bytes."""
        return self._services().direct.inbox_raw(protobuf_body, im_host=im_host)

    def direct_inbox(
        self,
        *,
        inbox_types: tuple[int, ...] = (0, 1),
        cursor: int = 0,
        limit: int = 50,
        im_host: str | None = None,
    ) -> IMResponse:
        """Fetch DM inbox via `POST /v1/message/get_by_user_combo` (protobuf cmd=204)."""
        return self._services().direct.inbox(
            inbox_types=inbox_types, cursor=cursor, limit=limit, im_host=im_host
        )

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
        return self._services().direct.conversations(
            sort_type=sort_type,
            cursor=cursor,
            con_type=con_type,
            limit=limit,
            inbox_type=inbox_type,
            im_host=im_host,
        )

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
        return self._services().direct.conversation_info(
            conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
            im_host=im_host,
        )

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
        return self._services().direct.create_conversation(
            participants,
            conversation_type=conversation_type,
            persistent=persistent,
            idempotent_id=idempotent_id,
            name=name,
            avatar_uri=avatar_uri,
            description=description,
            inbox_type=inbox_type,
            im_host=im_host,
        )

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
        return self._services().direct.messages(
            conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            anchor_index=anchor_index,
            limit=limit,
            im_host=im_host,
        )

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
        check: bool = False,
    ) -> IMResponse:
        """Send a text DM via `POST /v1/message/send` (cmd=100; decoded into `send_result`).

        TikTok can accept the request and still not deliver the message: see
        `send_result.refused` and `send_result.refusal`, or pass `check=True` to get
        `ActionBlocked` instead.
        """
        return self._services().direct.send(
            conversation_id,
            text,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            message_type=message_type,
            ticket=ticket,
            client_message_id=client_message_id,
            im_host=im_host,
            check=check,
        )

    def direct_share(
        self,
        conversation_id: str,
        post: str | Video,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        ticket: str = "",
        im_host: str | None = None,
        check: bool = False,
    ) -> IMResponse:
        """Send a TikTok post (a link, an ID, or a `Video`) as a direct message."""
        return self._services().direct.share_post(
            conversation_id,
            post if isinstance(post, Video) else self.video_info(post),
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            ticket=ticket,
            im_host=im_host,
            check=check,
        )

    def direct_send_photo(
        self,
        conversation_id: str,
        photo: str | Path,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        ticket: str = "",
        im_host: str | None = None,
        check: bool = False,
    ) -> IMResponse:
        """Send a picture (PNG, JPEG, or WebP) as a direct message. TikTok stores it encrypted."""
        data = Path(photo).expanduser().read_bytes()
        _, width, height = image_info(data)
        direct = self._services().direct
        uri, key = self._store_message_photo(data, direct.upload_config(im_host=im_host))
        return direct.send_picture(
            conversation_id,
            conversation_short_id=conversation_short_id,
            uri=uri,
            decrypt_key=key,
            width=width,
            height=height,
            conversation_type=conversation_type,
            ticket=ticket,
            im_host=im_host,
            check=check,
        )

    def stream_direct_events(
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
        """Yield direct messages, reactions, unsends, and typing as they happen.

        Starts from now: use `direct_messages` for older ones. What you do yourself, here or in
        the TikTok app, is left out unless `include_own` is set.

        When the connection drops it is reopened and the messages that were missed are fetched.
        The stream gives up with `MessagesDisconnected` after `max_reconnects` failed attempts in
        a row (0 never reconnects, `None` never gives up). `on_reconnect` is called before each
        attempt. It finishes after `max_events`, after `duration_s`, or soon after `stop()`
        returns True.
        """
        return self._services().direct.stream_events(
            include_own=include_own,
            max_events=max_events,
            duration_s=duration_s,
            recv_timeout=recv_timeout,
            max_reconnects=max_reconnects,
            on_reconnect=on_reconnect,
            stop=stop,
            im_host=im_host,
        )

    def direct_listener(self, **options: Any) -> DirectListener:
        """Handle direct messages with functions: register them with `.on(...)`, then `.run()`.

        Takes the same options as `stream_direct_events`, except `on_reconnect` and `stop`.
        """
        return DirectListener(self, **options)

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
        return self._services().direct.mark_read(
            conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            read_message_index=read_message_index,
            read_message_index_v2=read_message_index_v2,
            server_message_id=server_message_id,
            ticket=ticket,
            inbox_type=inbox_type,
            im_host=im_host,
        )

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
        return self._services().direct.delete_conversation(
            conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            last_message_index=last_message_index,
            inbox_type=inbox_type,
            im_host=im_host,
        )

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
        return self._services().direct.delete_message(
            conversation_id,
            conversation_short_id=conversation_short_id,
            message_id=message_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
            im_host=im_host,
        )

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
        return self._services().direct.recall_message(
            conversation_id,
            conversation_short_id=conversation_short_id,
            server_message_id=server_message_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
            im_host=im_host,
        )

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
        return self._services().direct.react(
            conversation_id,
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
            im_host=im_host,
        )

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
        return self._services().direct.typing(
            conversation_id,
            conversation_short_id=conversation_short_id,
            typing=typing,
            conversation_type=conversation_type,
            scene=scene,
            stay_time=stay_time,
            inbox_type=inbox_type,
            im_host=im_host,
        )
