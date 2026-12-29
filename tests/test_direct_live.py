"""Direct messages: live delivery, handlers, sharing, pictures, refusals, and reactions. No network."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import pytest
from curl_cffi import CurlError
from curl_cffi.const import CurlECode, CurlWsFlag

import tiktokrapi._live_engine as engine
from tiktokrapi import AsyncClient, Client, DirectEvent, LiveReconnect
from tiktokrapi import cli as cli_module
from tiktokrapi.cli import main as cli_main
from tiktokrapi.endpoints import interact as ep_interact
from tiktokrapi.endpoints.direct import im_ws_url, post_message_content
from tiktokrapi.exceptions import ActionBlocked, AuthError, MessagesDisconnected, UploadError
from tiktokrapi.im_proto import (
    DirectMessage,
    IMInboxPage,
    IMResponse,
    SendMessageResult,
    decode_fields,
    decode_message_body,
    field_bytes,
    field_map_str_str,
    field_str,
    field_varint,
    reaction_key,
)
from tiktokrapi.types import User, Video

ME, THEM, CHAT, SHORT = 10, 20, "0:1:10:20", 77
NOW_MS = 1_790_000_000_000
START = NOW_MS * 1000  # inbox positions are in microseconds


# --- building what TikTok sends -------------------------------------------------------------


def message(n: int, *, kind: int = 7, sender: int = THEM, content: Any = None, extra: bytes = b"") -> bytes:
    body = {"text": f"m{n}"} if content is None else content
    return b"".join([
        field_str(1, CHAT), field_varint(2, 1), field_varint(3, n), field_varint(5, SHORT), field_varint(6, kind),
        field_varint(7, sender), field_str(8, json.dumps(body)), field_varint(10, NOW_MS + n), extra,
    ])


def reaction(n: int, target: int, users: dict[str, list[int]]) -> bytes:
    listed = b"".join(
        field_bytes(15, field_str(1, key) + field_bytes(2, b"".join(
            field_bytes(1, field_varint(1, u)) for u in who)))
        for key, who in users.items()
    )
    return message(n, kind=70002, content={}, extra=field_map_str_str(9, {"s:server_message_id": str(target)}) + listed)


def envelope(cmd: int, body: bytes, *, inbox: int = 0) -> bytes:
    return b"".join([
        field_varint(1, cmd), field_varint(5, inbox), field_bytes(6, field_bytes(cmd, body)), field_varint(10, NOW_MS)
    ])


def frame(payload: bytes, *, encoding: str = "") -> bytes:
    return field_varint(3, 5) + field_varint(4, 1) + field_str(6, encoding) + field_str(7, "pb") + field_bytes(8, payload)


def pushed(raw: bytes, *, before: int, after: int, inbox: int = 0) -> bytes:
    notify = field_str(2, CHAT) + field_bytes(5, raw) + field_varint(6, before) + field_varint(7, after)
    return frame(envelope(500, notify, inbox=inbox))


def typing(status: int = 3) -> bytes:
    return frame(envelope(510, b"".join([
        field_varint(1, THEM), field_str(2, CHAT), field_varint(3, SHORT), field_varint(4, 1), field_varint(5, status)])))


def inbox_reply(*messages: bytes, inbox: int = 0, position: int = START, more: bool = False) -> bytes:
    page = field_varint(1, inbox) + b"".join(field_bytes(2, m) for m in messages)
    page += field_varint(4, int(more)) + field_varint(5, position)
    return envelope(204, field_bytes(1, page))


DROP = CurlError("reset", CurlECode.RECV_ERROR)


# --- a scripted TikTok ----------------------------------------------------------------------


class Reply:
    status_code = 200

    def __init__(self, content: bytes):
        self.content = content


class FakeSocket:
    def __init__(self, script: list[Any]):
        self.script, self.sent, self.closed = list(script), [], False

    def next(self) -> tuple[bytes, int]:
        item = self.script.pop(0) if self.script else DROP
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, tuple) else (item, int(CurlWsFlag.BINARY))


class SyncSocket(FakeSocket):
    def recv(self, *, timeout: float) -> tuple[bytes, int]:
        return self.next()

    def send_str(self, data: str) -> None:
        self.sent.append(data)

    def close(self) -> None:
        self.closed = True


class AsyncSocket(FakeSocket):
    async def recv(self, *, timeout: float) -> tuple[bytes, int]:
        return self.next()

    async def send_str(self, data: str) -> None:
        self.sent.append(data)

    async def __aenter__(self) -> AsyncSocket:
        return self

    async def __aexit__(self, *_: Any) -> None:
        self.closed = True


class TikTok:
    """Keeps an inbox, hands out scripted sockets, and records what is sent to it."""

    def __init__(self, *sockets: list[Any]):
        self.scripts = list(sockets)
        self.sockets: list[FakeSocket] = []
        self.urls: list[str] = []
        self.missed: list[bytes] = []  # inbox answers, used up in order; then the inbox is empty
        self.asked: list[tuple[int, int]] = []  # (inbox, position) of every request
        self.posts: list[tuple[str, dict[int, Any]]] = []
        self.sent = SendMessageResult(server_message_id=1)
        self.account: dict[str, Any] = {"user_id_str": str(ME)}
        self.lookups = 0

    def raw(self, _method: str, url: str, *, data: bytes = b"", **_: Any) -> Reply:
        request = {n: v for n, _, v in decode_fields(data)}
        body = {n: v for n, _, v in decode_fields(request[8])}[request[1]]
        self.posts.append((url, {n: v for n, _, v in decode_fields(body)}))
        if request[1] == 100:
            done = self.sent
            return Reply(envelope(100, b"".join([
                field_varint(1, done.server_message_id), field_varint(3, done.status),
                field_varint(5, done.check_code), field_str(6, done.check_message)])))
        if request[1] == 204:
            asked = {n: v for n, _, v in decode_fields(self.posts[-1][1][1])}
            self.asked.append((asked.get(1, 0), asked.get(2, 0)))
            if asked.get(3) != 1 and asked.get(1, 0) == 0 and self.missed:
                return Reply(self.missed.pop(0))
            return Reply(inbox_reply(inbox=asked.get(1, 0), position=asked.get(2, 0)))
        return Reply(envelope(request[1], b""))

    def signed(self, *_: Any, **__: Any) -> dict[str, Any]:
        self.lookups += 1
        return {"message": "success", "data": self.account}

    def connect(self, kind: Callable[[list[Any]], FakeSocket], url: str) -> FakeSocket:
        self.urls.append(url)
        self.sockets.append(kind(self.scripts.pop(0) if self.scripts else []))
        return self.sockets[-1]


class NoSigner:
    ua = "Mozilla/5.0"

    def sign(self, url: str, **_: Any) -> str:
        return url

    def close(self) -> None:
        pass


COOKIES = {"sessionid": "abc"}


def sync_client(tiktok: TikTok, monkeypatch: pytest.MonkeyPatch) -> Client:
    cl = Client(cookies=dict(COOKIES), signer=NoSigner(), warmup=False)
    monkeypatch.setattr(cl.http, "raw_request", tiktok.raw)
    monkeypatch.setattr(cl.http, "request", tiktok.signed)
    monkeypatch.setattr(cl.http, "ws_connect", lambda url, **_: tiktok.connect(SyncSocket, url))
    return cl


def async_client(tiktok: TikTok, monkeypatch: pytest.MonkeyPatch) -> AsyncClient:
    async def raw(*args: Any, **kwargs: Any) -> Reply:
        return tiktok.raw(*args, **kwargs)

    async def signed(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return tiktok.signed()

    cl = AsyncClient(cookies=dict(COOKIES), signer=NoSigner(), warmup=False)
    monkeypatch.setattr(cl.http, "raw_request", raw)
    monkeypatch.setattr(cl.http, "request", signed)
    monkeypatch.setattr(cl.http, "ws_connect", lambda url, **_: tiktok.connect(AsyncSocket, url))
    return cl


@pytest.fixture(params=["sync", "async"])
def stream(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[DirectEvent]]:
    """Collect a stream with `Client` and with `AsyncClient` until the scripted sockets run out."""
    monkeypatch.setattr(engine, "_MAX_DELAY", 0.0)

    def run(tiktok: TikTok, **options: Any) -> list[DirectEvent]:
        out: list[DirectEvent] = []
        options.setdefault("max_reconnects", len(tiktok.scripts) - 1)
        raises = options.pop("raises", MessagesDisconnected)

        async def collect() -> None:
            async with async_client(tiktok, monkeypatch) as cl:
                async for event in cl.stream_direct_events(**options):
                    out.append(event)

        def go() -> None:
            if request.param == "async":
                asyncio.run(collect())
                return
            with sync_client(tiktok, monkeypatch) as cl:
                for event in cl.stream_direct_events(**options):
                    out.append(event)

        if raises is None:
            go()
        else:
            with pytest.raises(raises):
                go()
        return out

    return run


@pytest.fixture(params=["sync", "async"])
def call(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    """Call one method on `Client` and on `AsyncClient`."""

    def run(tiktok: TikTok, method: str, *args: Any, **kwargs: Any) -> Any:
        async def later() -> Any:
            async with async_client(tiktok, monkeypatch) as cl:
                return await getattr(cl, method)(*args, **kwargs)

        if request.param == "async":
            return asyncio.run(later())
        with sync_client(tiktok, monkeypatch) as cl:
            return getattr(cl, method)(*args, **kwargs)

    return run


def said(events: list[DirectEvent]) -> list[str]:
    return [e.text or e.kind for e in events]


# --- receiving ------------------------------------------------------------------------------


def test_messages_arrive_as_events(stream):
    tiktok = TikTok([
        b"hi", typing(), typing(status=4),
        pushed(message(1), before=START, after=START + 1),
        pushed(message(2, kind=50001, content={"command_type": 6}), before=START + 1, after=START + 2),
        pushed(message(3, kind=8, content={"itemId": "99"}), before=START + 2, after=START + 3),
        pushed(message(6, kind=15), before=START + 3, after=START + 3),
        pushed(reaction(4, 1, {"e:love": [THEM], "e:😂": []}), before=START + 3, after=START + 4),
        pushed(message(5, kind=50021, content={"server_message_id": 1}), before=START + 4, after=START + 5),
    ])
    events = stream(tiktok)
    assert said(events) == ["typing", "m1", "post", "reaction", "unsent"]
    first, post, reacted, unsent = events[1:]
    assert (first.sender, first.conversation_id, first.conversation_short_id) == (THEM, CHAT, SHORT)
    assert first.is_message and first.message_id == 1 and not first.from_me and not first.is_request
    assert post.message is not None and post.message.post_id == "99" and post.text == ""
    assert reacted.reactions == {"❤️": [THEM]} and reacted.message_id == 1 and not reacted.is_message
    assert unsent.message_id == 1
    assert tiktok.sockets[0].sent[0] == "hi" and tiktok.sockets[0].closed


def test_your_own_messages_are_left_out_unless_asked_for(stream):
    script = [
        pushed(message(1, sender=ME), before=START, after=START + 1),
        pushed(message(2), before=START + 1, after=START + 2),
    ]
    assert said(stream(TikTok(list(script)))) == ["m2"]
    events = stream(TikTok(list(script)), include_own=True)
    assert [(e.text, e.from_me) for e in events] == [("m1", True), ("m2", False)]


def test_a_message_from_someone_new_is_marked_as_a_request(stream):
    events = stream(TikTok([pushed(message(1), before=START, after=START + 1, inbox=1)]))
    assert [e.is_request for e in events] == [True]


def test_a_drop_fetches_what_was_missed_without_repeats(stream):
    tiktok = TikTok(
        [pushed(message(1), before=START, after=START + 1), DROP],
        [pushed(message(3), before=START + 2, after=START + 3)],
    )
    # nothing is waiting on the first connection; the second finds m2, and m1 again
    tiktok.missed = [inbox_reply(), inbox_reply(message(2), message(1), position=START + 2)]
    notices: list[LiveReconnect] = []
    assert said(stream(tiktok, on_reconnect=notices.append)) == ["m1", "m2", "m3"]
    assert [n.attempt for n in notices] == [1]
    assert (0, START + 1) in tiktok.asked  # it resumed from the last message it had


def test_long_gaps_are_read_page_by_page(stream):
    tiktok = TikTok([])
    tiktok.missed = [
        inbox_reply(message(1), position=START + 1, more=True),
        inbox_reply(message(2), position=START + 2),
    ]
    assert said(stream(tiktok)) == ["m1", "m2"]


def test_an_inbox_that_does_not_move_forward_is_not_asked_forever(stream):
    tiktok = TikTok([])
    tiktok.missed = [inbox_reply(message(1), position=START, more=True)] * 50
    assert said(stream(tiktok)) == ["m1"]
    assert len(tiktok.missed) == 49


def test_a_gap_between_two_live_messages_is_filled(stream):
    tiktok = TikTok([
        pushed(message(1), before=START, after=START + 1),
        pushed(message(3), before=START + 2, after=START + 3),
    ])
    tiktok.missed = [inbox_reply(), inbox_reply(message(2), message(3), position=START + 3)]
    assert sorted(said(stream(tiktok))) == ["m1", "m2", "m3"]


def test_a_message_in_an_unknown_format_is_fetched_instead(stream):
    tiktok = TikTok([frame(b"\x01\x02", encoding="__lz4")])
    tiktok.missed = [inbox_reply(), inbox_reply(message(1), position=START + 1)]
    assert said(stream(tiktok)) == ["m1"]


def test_limits_and_stop(stream):
    many = [pushed(message(n), before=START + n - 1, after=START + n) for n in range(1, 9)]
    assert said(stream(TikTok(list(many)), max_events=2, raises=None)) == ["m1", "m2"]
    assert stream(TikTok(list(many)), stop=lambda: True, raises=None) == []


def test_an_expired_login_is_reported_at_once(stream):
    tiktok = TikTok([])
    tiktok.account = {"error_code": 1}
    assert stream(tiktok, raises=AuthError) == [] and tiktok.sockets == []


def test_the_connection_introduces_itself_like_the_website():
    url = im_ws_url("7300000000000000001", im_host="im-api-sg.tiktok.com")
    assert url.startswith("wss://im-ws-sg.tiktok.com/ws/v2?aid=1459&fpid=9&device_id=7300000000000000001&")
    assert "&access_key=c4226d3e53f5de6da0b5fb4eef26107b&" in url


# --- handlers -------------------------------------------------------------------------------


def test_handlers(monkeypatch):
    monkeypatch.setattr(engine, "_MAX_DELAY", 0.0)
    script = [
        typing(),
        pushed(message(1), before=START, after=START + 1),
        pushed(message(2, kind=1802, content={}), before=START + 1, after=START + 2),
    ]

    def attach(bot: Any) -> dict[str, list[str]]:
        got: dict[str, list[str]] = {}
        for kind in ("message", "text", "picture", "typing", "all"):
            bot.on(kind)(lambda e, k=kind: got.setdefault(k, []).append(e.kind))
        with pytest.raises(ValueError, match="unknown event kind 'chat'"):
            bot.on("chat")
        return got

    want = {"typing": ["typing"], "all": ["typing", "text", "picture"], "text": ["text"],
            "message": ["text", "picture"], "picture": ["picture"]}
    with sync_client(TikTok(list(script)), monkeypatch) as cl:
        bot = cl.direct_listener(max_events=3)
        got = attach(bot)
        bot.run()
    assert got == want

    async def later() -> dict[str, list[str]]:
        async with async_client(TikTok(list(script)), monkeypatch) as ac:
            listener = ac.direct_listener(max_events=3)
            seen = attach(listener)

            @listener.on("text")
            async def slow(event: DirectEvent) -> None:
                await asyncio.sleep(0)
                listener.stop()

            await listener.run()
            return seen

    assert asyncio.run(later()) == {k: [v for v in vs if v != "picture"] for k, vs in want.items() if k != "picture"}


# --- sending --------------------------------------------------------------------------------

GUIDELINES = json.dumps({"status_code": 7195, "status_msg": {"msg_content": {
    "tips": "This may break our rules, and was not sent. If this was a mistake, {{1}} so we can look."}}})
NOT_ALLOWED = json.dumps({"status_msg": {"msg_content": {}, "notice_code": "receiver_permission_off"}})


@pytest.mark.parametrize(("raw", "words"), [
    (GUIDELINES, "This may break our rules, and was not sent."),
    (NOT_ALLOWED, "This person doesn't accept messages from you."),
    ("not json", "TikTok gave no reason (code 2)."),
])
def test_a_refused_message_says_why(call, raw, words):
    tiktok = TikTok()
    tiktok.sent = SendMessageResult(server_message_id=1, status=3, check_code=2, check_message=raw)
    reply = call(tiktok, "direct_send", CHAT, "hello", conversation_short_id=SHORT)
    assert reply.status_code == 0 and reply.send_result.refused and reply.send_result.refusal == words
    with pytest.raises(ActionBlocked) as caught:
        call(tiktok, "direct_send", CHAT, "hello", conversation_short_id=SHORT, check=True)
    assert words in str(caught.value) and caught.value.status_code == 2


def test_a_delivered_message_is_not_refused(call):
    reply = call(TikTok(), "direct_send", CHAT, "hello", conversation_short_id=SHORT, check=True)
    assert not reply.send_result.refused and reply.send_result.refusal == ""


def make_post(**extra: Any) -> Video:
    return Video.model_validate({
        "id": "99", "author": {"id": "5", "uniqueId": "ada", "secUid": "S5", "avatarThumb": "a.jpg"},
        "video": {"cover": "c.jpg", "width": 576, "height": 1024}, **extra})


def test_sharing_a_post(call):
    tiktok = TikTok()
    call(tiktok, "direct_share", CHAT, make_post(), conversation_short_id=SHORT)
    body = tiktok.posts[-1][1]
    content = json.loads(body[4])
    assert body[6] == 8 and content["aweType"] == 800 and content["itemId"] == "99"
    assert (content["uid"], content["secUID"], content["content_name"]) == ("5", "S5", "ada")
    assert content["cover_url"] == {"url_list": ["c.jpg"], "uri": "c.jpg"}
    assert post_message_content(make_post(images=["p.jpg"]))["aweType"] == 810


PNG = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + (64).to_bytes(4, "big") + (48).to_bytes(4, "big") + b"\x08\x02\0\0\0"


class StoreReply:
    status_code, text = 200, ""

    def __init__(self, result: Any):
        self.result = result

    def json(self) -> Any:
        return {"Result": self.result}


def test_pictures_are_stored_encrypted_then_sent(monkeypatch, tmp_path):
    photo = tmp_path / "p.png"
    photo.write_bytes(PNG)
    tiktok, calls = TikTok(), []
    stored: dict[str, Any] = {"Uri": "plain", "Encryption": {"Uri": "secret-uri", "SecretKey": "k3y"}}
    place = b"".join([field_varint(1, 1), field_str(2, "space1"), field_str(3, "store.test"), field_str(6, "ak"),
                      field_str(7, "tok"), field_str(8, "sk")])

    def raw(method: str, url: str, *, data: Any = b"", **kwargs: Any) -> Any:
        if "im-api" in url:
            return Reply(envelope(2059, field_bytes(1, place))) if "upload_config" in url else tiktok.raw(method, url, data=data)
        calls.append((url, data))
        if "Apply" in url:
            store = {"StoreUri": "u1", "Auth": "permit"}
            return StoreReply({"UploadAddress": {"UploadHosts": ["up.test"], "SessionKey": "s1", "StoreInfos": [store]}})
        return StoreReply({"Results": [stored]})

    with sync_client(tiktok, monkeypatch) as cl:
        monkeypatch.setattr(cl.http, "raw_request", raw)
        cl.direct_send_photo(CHAT, photo, conversation_short_id=SHORT)
        assert calls[0][0].startswith("https://store.test/?") and "ServiceId=space1" in calls[0][0]
        assert json.loads(calls[2][1])["Functions"][0]["name"] == "Encryption"
        body = tiktok.posts[-1][1]
        card = {n: v for n, _, v in decode_fields({n: v for n, _, v in decode_fields(body[13])}[4])}
        image = {n: v for n, _, v in decode_fields(card[1])}
        assert (body[6], body[14], image[1], image[6]) == (1802, b"private_image", b"secret-uri", b"k3y")
        assert {n: v for n, _, v in decode_fields(image[5])} == {1: 64, 2: 48}

        sent = len(tiktok.posts)
        stored.pop("Encryption")
        with pytest.raises(UploadError, match="did not encrypt"):
            cl.direct_send_photo(CHAT, photo, conversation_short_id=SHORT)
        assert len(tiktok.posts) == sent  # an unencrypted picture must never go out


# --- reactions ------------------------------------------------------------------------------


@pytest.mark.parametrize(("given", "sent"), [("❤️", "e:love"), ("❤", "e:love"), ("😂", "e:😂"), ("e:😂", "e:😂")])
def test_reaction_names(given, sent):
    assert reaction_key(given) == sent


def test_reactions_carry_your_id(call):
    tiktok = TikTok()
    call(tiktok, "direct_react", CHAT, conversation_short_id=SHORT, server_message_id=1, key="😂")
    change = {n: v for n, _, v in decode_fields(tiktok.posts[-1][1][1])}
    asked = {n: v for n, _, v in decode_fields(change[6])}
    assert (asked[2].decode(), asked[4]) == ("e:😂", str(ME).encode())


def test_your_id_is_looked_up_once_per_login(monkeypatch):
    tiktok = TikTok()
    with sync_client(tiktok, monkeypatch) as cl:
        direct = cl._services().direct
        assert direct.own_id() == direct.own_id() == ME and tiktok.lookups == 1
        cl.http.cookies["sessionid"] = "someone else"
        tiktok.account = {"user_id": 30}
        assert direct.own_id() == 30


def test_reactions_and_unsent_state_are_read_from_history():
    raw = message(1, extra=field_varint(12, 3) + field_bytes(
        15, field_str(1, "e:love") + field_bytes(2, field_bytes(1, field_varint(1, ME)))))
    found = decode_message_body(raw)
    assert found.reactions == {"❤️": [ME]} and found.unsent and found.kind == "text"


# --- follow ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("method", "relation", "ok"), [
    ("follow", 1, True), ("follow", 2, True), ("follow", 3, True), ("follow", None, True), ("follow", 0, False),
    ("unfollow", 0, True), ("unfollow", 6, True), ("unfollow", 1, False),
])
def test_follow_is_confirmed_on_the_profile(monkeypatch, method, relation, ok):
    monkeypatch.setattr(ep_interact, "FOLLOW_CHECKS", (0.0, 0.0))
    user = User(id="5", uniqueId="ada", secUid="S5", relation=relation)

    def go(check: bool) -> None:
        with sync_client(TikTok(), monkeypatch) as cl:
            monkeypatch.setattr(cl.http, "request", lambda *_, **__: {"status_code": 0, "follow_status": 1})
            monkeypatch.setattr(type(cl._services().users), "detail", lambda self, **_: user)
            getattr(cl, method)("ada", check=check)

    async def later(check: bool) -> None:
        async def detail(self: Any, **_: Any) -> User:
            return user

        async def request(*_: Any, **__: Any) -> dict[str, Any]:
            return {"status_code": 0}

        async with async_client(TikTok(), monkeypatch) as cl:
            monkeypatch.setattr(cl.http, "request", request)
            monkeypatch.setattr(type(cl.services.users), "detail", detail)
            await getattr(cl, method)("ada", check=check)

    go(check=False)
    for attempt in (lambda: go(check=True), lambda: asyncio.run(later(check=True))):
        if ok:
            attempt()
        else:
            with pytest.raises(ActionBlocked, match="answered OK but ignored"):
                attempt()


@pytest.mark.parametrize(("method", "args", "answer", "says"), [
    ("like", (), {"is_digg": 0}, None), ("like", (), {}, None), ("like", (), {"is_digg": 1}, "ignored the like"),
    ("unlike", (), {"is_digg": 1}, None), ("unlike", (), {"is_digg": 0}, "ignored the unlike"),
    ("comment", ("hi",), {"comment": {"status": 1}}, None), ("comment", ("hi",), {}, None),
    ("comment", ("hi",), {"comment": {"status": 2}}, "isn't showing it"),
])
def test_dropped_likes_and_comments_are_noticed(monkeypatch, method, args, answer, says):
    answer = {"status_code": 0, **answer}

    def go(check: bool) -> Any:
        with sync_client(TikTok(), monkeypatch) as cl:
            monkeypatch.setattr(cl.http, "request", lambda *_, **__: answer)
            return getattr(cl, method)("123", *args, check=check)

    async def later(check: bool) -> Any:
        async def request(*_: Any, **__: Any) -> dict[str, Any]:
            return answer

        async with async_client(TikTok(), monkeypatch) as cl:
            monkeypatch.setattr(cl.http, "request", request)
            return await getattr(cl, method)("123", *args, check=check)

    assert go(check=False) == answer
    for attempt in (lambda: go(check=True), lambda: asyncio.run(later(check=True))):
        if says is None:
            assert attempt() == answer
        else:
            with pytest.raises(ActionBlocked, match=says):
                attempt()


# --- command line ---------------------------------------------------------------------------


class FakeClient:
    events: list[DirectEvent] = []
    result = SendMessageResult(server_message_id=5)
    messages: list[DirectMessage] = []

    class http:
        is_logged_in = True

    def __enter__(self) -> FakeClient:
        return self

    def __exit__(self, *_: Any) -> None:
        pass

    def stream_direct_events(self, **options: Any) -> Any:
        self.options = options
        return iter(self.events)

    def direct_send(self, *_: Any, **__: Any) -> IMResponse:
        return IMResponse(cmd=100, send_result=self.result)

    direct_share = direct_send_photo = direct_send

    def account_info(self) -> dict[str, Any]:
        return {"data": {"user_id_str": str(ME)}}

    def direct_inbox(self, **_: Any) -> IMResponse:
        return IMResponse(inboxes=[IMInboxPage(messages=self.messages)])


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Callable[..., tuple[int, str, str]]:
    client = FakeClient()
    monkeypatch.setattr(cli_module, "_open_client", lambda args: client)

    def go(*argv: str) -> tuple[int, str, str]:
        try:
            code = cli_main(list(argv))
        except SystemExit as exc:
            code = exc.code
        out = capsys.readouterr()
        return int(code or 0), out.out, out.err

    return go


def test_dm_watch(run, monkeypatch):
    text = DirectMessage(message_type=7, content='{"text": "he\\u001bllo"}', sender=THEM, content_pb=b"\xff")
    post = DirectMessage(message_type=8, content='{"itemId": "99"}', sender=THEM)
    monkeypatch.setattr(FakeClient, "events", [
        DirectEvent("text", sender=THEM, message=text), DirectEvent("post", sender=THEM, message=post, is_request=True),
        DirectEvent("typing", sender=THEM), DirectEvent("reaction", sender=THEM, reactions={"❤️": [THEM, ME]}),
        DirectEvent("reaction", sender=THEM), DirectEvent("unsent", sender=ME, from_me=True),
    ])
    code, out, _ = run("dm", "watch")
    lines = [" ".join(ln.split()[1:]) for ln in out.splitlines() if "User 20" in ln or "You" in ln]
    assert code == 0 and lines == [
        "User 20 hello", "User 20 Shared a post: https://www.tiktok.com/@/video/99 message request",
        "User 20 is typing…", "User 20 reacted ❤️ 2", "User 20 removed a reaction", "You unsent a message"]
    code, out, _ = run("dm", "watch", "--json")
    rows = [json.loads(ln) for ln in out.splitlines()]
    assert code == 0 and rows[0]["message"]["text"] == "he\x1bllo" and rows[1]["message"]["post_id"] == "99"


@pytest.mark.parametrize("action", ["send", "share", "photo"])
def test_a_refused_message_fails_the_command(run, monkeypatch, tmp_path, action):
    photo = tmp_path / "p.png"
    photo.write_bytes(PNG)
    argv = ["dm", action, CHAT, str(photo), "--short-id", str(SHORT)]
    code, out, _ = run(*argv)
    assert code == 0 and "Sent" in out
    monkeypatch.setattr(FakeClient, "result", SendMessageResult(status=3, check_code=2, check_message=NOT_ALLOWED))
    code, out, err = run(*argv)
    assert (code, out) == (1, "") and "This person doesn't accept messages from you." in err


def test_inbox_leaves_out_bookkeeping_and_deleted_messages(run, monkeypatch):
    def text(words: str, **extra: Any) -> DirectMessage:
        return DirectMessage(message_type=7, content=json.dumps({"text": words}), sender=THEM, create_time=NOW_MS, **extra)

    monkeypatch.setattr(FakeClient, "messages", [
        text("hello"), text("deleted", status=1), DirectMessage(message_type=7, status=3, sender=THEM, create_time=NOW_MS),
        DirectMessage(message_type=15, content="placeholder"), DirectMessage(message_type=50001, content="{}"),
        DirectMessage(message_type=50021), DirectMessage(message_type=70002),
    ])
    code, out, _ = run("inbox")
    assert code == 0 and "2 messages" in out and "hello" in out and "(unsent)" in out
    assert not [w for w in ("deleted", "placeholder", "Not a text message") if w in out]
    code, out, _ = run("inbox", "--json")
    assert len(json.loads(out)["messages"]) == 7


def test_inbox_json_survives_pictures(run, monkeypatch):
    monkeypatch.setattr(FakeClient, "messages", [DirectMessage(message_type=1802, content_pb=b"\xff\x00")])
    code, out, _ = run("inbox", "--json")
    assert code == 0 and json.loads(out)["messages"][0]["kind"] == "picture"
