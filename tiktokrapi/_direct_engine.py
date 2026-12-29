"""Rules for receiving direct messages live, shared by the sync and async services. No I/O here.

TikTok pushes new messages over a WebSocket and gives each one a position in the inbox. After a
drop, asking the inbox for everything past the last position returns what was missed.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from . import exceptions
from ._live_engine import StreamState
from .im_proto import (
    CMD_INPUT_STATUS_NOTIFY,
    CMD_NEW_MESSAGE_NOTIFY,
    INPUT_STATUS_TYPING,
    MSG_TYPE_REACTION,
    MSG_TYPE_UNSENT,
    WIRE_BYTES,
    WIRE_VARINT,
    DirectMessage,
    IMInboxPage,
    decode_fields,
    decode_message_body,
    decode_response_envelope,
)

HEARTBEAT = "hi"  # TikTok answers with the same word
HEARTBEAT_MS = 20_000
INBOXES = (0, 1)  # your chats, and message requests

DIRECT_EVENT_KINDS = ("text", "post", "picture", "other", "reaction", "unsent", "typing")



@dataclass
class DirectEvent:
    """Something that happened in your direct messages."""

    kind: str
    """`text`, `post`, `picture`, `other`, `reaction`, `unsent`, or `typing`."""
    conversation_id: str = ""
    conversation_short_id: int = 0
    conversation_type: int = 1
    sender: int = 0
    """The user ID of whoever did it."""
    from_me: bool = False
    message_id: int = 0
    """The message this is about. Empty for `typing`."""
    message: DirectMessage | None = None
    """The new message. Only set when `is_message`."""
    reactions: dict[str, list[int]] = field(default_factory=dict)
    """For `reaction`: every reaction now on the message, as emoji -> user IDs."""
    is_request: bool = False
    """Whether it came from someone who is not in your chats yet."""
    key: tuple[object, ...] | None = field(default=None, repr=False)

    @property
    def is_message(self) -> bool:
        return self.message is not None

    @property
    def text(self) -> str:
        """The words of a text message, otherwise an empty string."""
        return self.message.text if self.message is not None and self.kind == "text" else ""


def message_event(message: DirectMessage, *, own_id: int, inbox_type: int = 0) -> DirectEvent | None:
    """Turn a delivered message into an event, or None if it is housekeeping for the app."""
    kind, about = message.kind, message.server_message_id
    if message.message_type == MSG_TYPE_REACTION:
        kind, about = "reaction", _target(message)
    elif message.message_type == MSG_TYPE_UNSENT:
        kind, about = "unsent", _target(message)
    elif message.status or not message.visible:
        return None
    delivered = kind not in ("reaction", "unsent")
    return DirectEvent(
        kind=kind,
        conversation_id=message.conversation_id,
        conversation_short_id=message.conversation_short_id,
        conversation_type=message.conversation_type,
        sender=message.sender,
        from_me=bool(own_id) and message.sender == own_id,
        message_id=about,
        message=message if delivered else None,
        reactions=message.reactions if kind == "reaction" else {},
        is_request=inbox_type == 1,
        key=(kind, message.server_message_id) if message.server_message_id else None,
    )


def _target(message: DirectMessage) -> int:
    """The ID of the message that a reaction or an unsend is about."""
    found = message.ext.get("s:server_message_id", "")
    if not found:
        try:
            found = json.loads(message.content or "{}").get("server_message_id", "")
        except (ValueError, AttributeError):
            found = ""
    return int(found) if str(found).isdigit() else 0


def _typing_event(buf: bytes, own_id: int) -> DirectEvent | None:
    event, status = DirectEvent("typing"), 0
    for number, wire, value in decode_fields(buf):
        if number == 1 and wire == WIRE_VARINT:
            event.sender = int(value)
        elif number == 2 and wire == WIRE_BYTES:
            event.conversation_id = value.decode("utf-8", "replace")
        elif number == 3 and wire == WIRE_VARINT:
            event.conversation_short_id = int(value)
        elif number == 4 and wire == WIRE_VARINT:
            event.conversation_type = int(value)
        elif number == 5 and wire == WIRE_VARINT:
            status = int(value)
    event.from_me = bool(own_id) and event.sender == own_id
    return event if status == INPUT_STATUS_TYPING else None


class DirectStreamState(StreamState):
    """What a message stream has to remember between connections."""

    _lost = exceptions.MessagesDisconnected
    _what = "your messages"

    def __init__(self, *, own_id: int = 0, **options: object):
        super().__init__(**options)  # type: ignore[arg-type]
        self.own_id = own_id
        self.include_own = True
        self.positions: dict[int, int] = {}
        self.behind = False
        """Something was missed, or could not be read; the inbox has to be asked."""

    def start_at(self, server_time_ms: int) -> None:
        """Begin with messages sent after this moment. Positions are times in microseconds."""
        self.positions = dict.fromkeys(INBOXES, server_time_ms * 1000)

    def new(self, events: Iterable[DirectEvent | None]) -> Iterator[DirectEvent]:
        """Yield events that were not seen before, up to the caller's limit."""
        for event in events:
            if self.finished():
                return
            if event is None or not self._first_time(event.key):
                continue
            if self.include_own or not event.from_me:
                self._count += 1
                yield event

    def read_frame(self, raw: bytes, flags: int) -> DirectEvent | None:
        """Decode one socket message. Heartbeat answers and housekeeping return None."""
        self.heard(flags)
        if raw == HEARTBEAT.encode():
            return None
        try:
            return self._decode(raw)
        except (ValueError, IndexError, TypeError):
            self.behind = True  # do not lose it: the inbox has the same message in a known format
            return None

    def _decode(self, raw: bytes) -> DirectEvent | None:
        encoding, payload = b"", b""
        for number, wire, value in decode_fields(raw):
            if number == 6 and wire == WIRE_BYTES:
                encoding = bytes(value)
            elif number == 8 and wire == WIRE_BYTES:
                payload = bytes(value)
        if encoding:
            raise ValueError(f"unknown encoding {encoding!r}")
        reply = decode_response_envelope(payload)
        body = reply.body_fields.get(reply.cmd, [b""])[0]
        if reply.cmd == CMD_INPUT_STATUS_NOTIFY:
            return _typing_event(body, self.own_id)
        if reply.cmd != CMD_NEW_MESSAGE_NOTIFY:
            return None
        message, before, after = b"", 0, 0
        for number, wire, value in decode_fields(body):
            if number == 5 and wire == WIRE_BYTES:
                message = bytes(value)
            elif number == 6 and wire == WIRE_VARINT:
                before = int(value)
            elif number == 7 and wire == WIRE_VARINT:
                after = int(value)
        here = self.positions.get(reply.inbox_type, 0)
        if before > here:
            self.behind = True  # there was something between the last message and this one
        else:
            self._move(reply.inbox_type, after)
        return message_event(
            decode_message_body(message), own_id=self.own_id, inbox_type=reply.inbox_type
        )

    def read_inbox(self, page: IMInboxPage) -> list[DirectEvent | None]:
        """Events for the messages an inbox request returned, oldest first."""
        ordered = sorted(page.messages, key=lambda m: m.create_time)
        return [message_event(m, own_id=self.own_id, inbox_type=page.inbox_type) for m in ordered]

    def _move(self, inbox_type: int, position: int) -> None:
        self.positions[inbox_type] = max(position, self.positions.get(inbox_type, 0))

    def caught_up(self, page: IMInboxPage) -> bool:
        """Remember how far the inbox was read. Returns whether that was all of it.

        Call it only after the page's events were handed over.
        """
        here = self.positions.get(page.inbox_type, 0)
        self._move(page.inbox_type, page.next_cursor)
        return not page.has_more or page.next_cursor <= here
