"""LIVE streaming: reconnecting, ending, limits, and handlers. No network beyond localhost."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import socket
import struct
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from curl_cffi import CurlError
from curl_cffi.const import CurlECode, CurlWsFlag

import tiktokrapi._live_engine as engine
from tiktokrapi import AsyncClient, Client, LiveReconnect
from tiktokrapi.cli import main as cli_main
from tiktokrapi.exceptions import AuthError, LiveDisconnected, NetworkError, NotLive
from tiktokrapi.im_proto import field_bytes, field_str, field_varint
from tiktokrapi.webcast_proto import (
    FRAME_TYPE_HEARTBEAT,
    FRAME_TYPE_MSG,
    LiveEvent,
    decode_base_proto_message,
    decode_push_frame,
    encode_push_frame,
)

ROOM = "7001"


# --- building what TikTok sends -------------------------------------------------------------


def message(method: str, msg_id: int, *fields: bytes) -> bytes:
    return b"".join([field_str(1, method), field_bytes(2, b"".join(fields)), field_varint(3, msg_id)])


def user(name: str) -> bytes:
    return field_varint(1, 9) + field_str(38, name)


def chat(n: int) -> bytes:
    return message("WebcastChatMessage", n, field_bytes(2, user("ada")), field_str(3, f"m{n}"))


def control(action: int, msg_id: int = 900) -> bytes:
    return message("WebcastControlMessage", msg_id, field_varint(2, action))


def rose(msg_id: int, *, end: bool, count: int = 5) -> bytes:
    gift = field_varint(10, 1) + field_varint(12, 1) + field_str(16, "Rose")
    fields = [field_varint(2, 5655), field_varint(5, count), field_bytes(7, user("bob")), field_bytes(15, gift)]
    return message("WebcastGiftMessage", msg_id, *fields, *([field_varint(9, 1)] if end else []))


def batch(*messages: bytes, cursor: str = "c0", push: str = "") -> bytes:
    return b"".join([
        *(field_bytes(1, m) for m in messages),
        field_str(2, cursor), field_varint(3, 1), field_str(5, f"ext-{cursor}"),
        *([field_str(10, push)] if push else []),
    ])


def frame(*messages: bytes, cursor: str = "c1") -> bytes:
    return encode_push_frame(log_id=1, payload_type=FRAME_TYPE_MSG, payload=batch(*messages, cursor=cursor))


def said(events: list[LiveEvent]) -> list[str]:
    return [e.chat.content if e.chat else e.kind for e in events]


# --- a scripted TikTok ----------------------------------------------------------------------


class Reply:
    def __init__(self, content: bytes, status_code: int = 200):
        self.content, self.status_code = content, status_code
        self.text = content.decode("utf-8", "replace")

    def json(self) -> Any:
        return json.loads(self.text)


class FakeSocket:
    """Plays a script of frames and exceptions, then reports the connection as lost."""

    def __init__(self, script: list[Any]):
        self.script, self.sent, self.closed = list(script), [], False

    def next(self) -> tuple[bytes, int]:
        item = self.script.pop(0) if self.script else CurlError("reset", CurlECode.RECV_ERROR)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, tuple) else (item, int(CurlWsFlag.BINARY))


class SyncSocket(FakeSocket):
    def recv(self, *, timeout: float) -> tuple[bytes, int]:
        return self.next()

    def send_binary(self, data: bytes) -> None:
        self.sent.append(data)

    def close(self) -> None:
        self.closed = True


class AsyncSocket(FakeSocket):
    async def recv(self, *, timeout: float) -> tuple[bytes, int]:
        return self.next()

    async def send_binary(self, data: bytes) -> None:
        self.sent.append(data)

    async def __aenter__(self) -> AsyncSocket:
        return self

    async def __aexit__(self, *_: Any) -> None:
        self.closed = True


class TikTok:
    """Answers the three requests a stream makes and hands out scripted sockets."""

    def __init__(self, *sockets: list[Any], first: tuple[bytes, ...] = (), push: str = "wss://live.test/"):
        self.scripts, self.first, self.push = list(sockets), first, push
        self.alive: bool | Exception = True
        self.polls: list[Any] = []  # replies after the first; an empty list repeats the first
        self.urls: list[str] = []
        self.sockets: list[FakeSocket] = []
        self.fetches = 0

    def request(self, _method: str, url: str, **_: Any) -> Reply:
        if "check_alive" in url:
            if isinstance(self.alive, Exception):
                raise self.alive
            return Reply(json.dumps({"data": [{"room_id_str": ROOM, "alive": self.alive}]}).encode())
        self.fetches += 1
        if self.fetches > 1 and self.polls:
            item = self.polls.pop(0)
            if isinstance(item, Exception):
                raise item
            return Reply(item)
        return Reply(batch(*self.first, push=self.push))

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


@pytest.fixture(params=["sync", "async"])
def stream(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[LiveEvent]]:
    """Collect a stream from a scripted TikTok with `Client` and with `AsyncClient`."""
    monkeypatch.setattr(engine, "_MAX_DELAY", 0.0)

    def run(tiktok: TikTok, **options: Any) -> list[LiveEvent]:
        out: list[LiveEvent] = options.pop("into", [])
        if request.param == "sync":
            with Client(signer=NoSigner(), warmup=False) as cl:
                monkeypatch.setattr(cl.http, "raw_request", tiktok.request)
                monkeypatch.setattr(cl.http, "ws_connect", lambda url, **_: tiktok.connect(SyncSocket, url))
                for event in cl.stream_live_events(ROOM, **options):
                    out.append(event)
            return out

        async def collect() -> None:
            async def raw_request(*args: Any, **kwargs: Any) -> Reply:
                return tiktok.request(*args, **kwargs)

            async with AsyncClient(signer=NoSigner(), warmup=False) as cl:
                monkeypatch.setattr(cl.http, "raw_request", raw_request)
                monkeypatch.setattr(cl.http, "ws_connect", lambda url, **_: tiktok.connect(AsyncSocket, url))
                async for event in cl.stream_live_events(ROOM, **options):
                    out.append(event)

        asyncio.run(collect())
        return out

    return run


# --- reconnecting ---------------------------------------------------------------------------


def test_a_drop_resumes_where_it_left_off_without_repeats(stream):
    tiktok = TikTok(
        [frame(chat(2), cursor="c2"), CurlError("reset", CurlECode.RECV_ERROR)],
        [frame(chat(2), chat(3), cursor="c3"), frame(control(3))],
        first=(chat(1),),
    )
    notices: list[LiveReconnect] = []
    assert said(stream(tiktok, on_reconnect=notices.append)) == ["m1", "m2", "m3", "end"]
    assert "cursor=c0&" in tiktok.urls[0] and "cursor=c2&" in tiktok.urls[1]
    assert "internal_ext=ext-c2" in tiktok.urls[1]
    assert [n.attempt for n in notices] == [1] and "reset" in str(notices[0].error)
    assert all(s.closed for s in tiktok.sockets)


def test_a_close_from_tiktok_is_a_drop_not_a_crash(stream):
    close = (struct.pack("!H", 1000) + b"bye", int(CurlWsFlag.CLOSE))
    tiktok = TikTok([frame(chat(1)), close], [frame(chat(2)), frame(control(3))])
    assert said(stream(tiktok)) == ["m1", "m2", "end"]


def test_rate_limits_and_network_errors_while_reconnecting_are_retried(stream):
    tiktok = TikTok([frame(chat(1))], [frame(control(3))])
    tiktok.polls = [AuthError("403"), NetworkError("offline"), batch(push="wss://live.test/")]
    attempts: list[int] = []
    assert said(stream(tiktok, on_reconnect=lambda r: attempts.append(r.attempt))) == ["m1", "end"]
    assert attempts == [1, 2, 3]


@pytest.mark.parametrize(("limit", "tries"), [(0, 0), (2, 2)])
def test_giving_up_raises_after_handing_over_what_arrived(stream, limit, tries):
    got: list[LiveEvent] = []
    attempts: list[int] = []
    with pytest.raises(LiveDisconnected, match="lost") as caught:
        stream(TikTok([frame(chat(1))]), into=got, max_reconnects=limit, on_reconnect=lambda r: attempts.append(r.attempt))
    assert said(got) == ["m1"] and len(attempts) == tries
    assert isinstance(caught.value, NetworkError) and caught.value.__cause__ is not None


def test_bugs_are_not_mistaken_for_a_lost_connection(stream):
    with pytest.raises(TypeError):
        stream(TikTok([TypeError("unexpected keyword argument 'timeout'")]))


def test_errors_on_the_first_request_are_raised_as_they_are(stream):
    tiktok = TikTok()
    tiktok.request = lambda *_, **__: (_ for _ in ()).throw(AuthError("403"))  # type: ignore[method-assign]
    with pytest.raises(AuthError):
        stream(tiktok)


def test_a_silent_connection_is_replaced(stream, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    timeout = CurlError("timed out", CurlECode.OPERATION_TIMEDOUT)

    class Slow(list):
        def pop(self, _i: int = 0) -> Any:
            clock[0] += 11
            return timeout

        def __bool__(self) -> bool:
            return True

    tiktok = TikTok([], [frame(control(3))])
    connect = tiktok.connect

    def first_is_silent(kind, url):
        sock = connect(kind, url)
        if len(tiktok.sockets) == 1:
            sock.script = Slow()
        return sock

    tiktok.connect = first_is_silent  # type: ignore[method-assign]
    errors: list[str] = []
    assert said(stream(tiktok, on_reconnect=lambda r: errors.append(str(r.error)))) == ["end"]
    assert errors == ["TikTok stopped answering"]
    assert decode_push_frame(tiktok.sockets[0].sent[0]).payload_type == FRAME_TYPE_HEARTBEAT


def test_waits_grow_and_reset_after_a_stable_connection(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(engine.random, "uniform", lambda *_: 1.0)
    state = engine.StreamState(max_reconnects=None)
    assert [state.next_try(OSError()).delay for _ in range(7)] == [1, 2, 4, 8, 16, 30, 30]
    state.connected(0)
    state.read(frame(chat(1)), 0)
    assert state.next_try(OSError()).attempt == 8  # connected, but not for long enough to trust
    clock[0] = 11
    state.read(frame(chat(2)), 0)
    assert state.next_try(OSError()).attempt == 1


# --- ending ---------------------------------------------------------------------------------


@pytest.mark.parametrize("action", [3, 4])
def test_the_end_is_the_last_event(stream, action):
    events = stream(TikTok([frame(chat(1), control(action), chat(2)), frame(chat(3))]))
    assert said(events) == ["m1", "end"]
    assert events[-1].ended and not events[0].ended


def test_pausing_does_not_end_the_stream(stream):
    assert said(stream(TikTok([frame(control(1, 1), control(2, 2), control(3, 3))]))) == ["pause", "resume", "end"]


def test_an_end_missed_during_a_drop_is_still_reported(stream):
    tiktok = TikTok([frame(chat(1))])
    checks = iter([True, False])
    request = tiktok.request

    def dies_later(method: str, url: str, **kw: Any) -> Reply:
        if "check_alive" in url:
            tiktok.alive = next(checks)
        return request(method, url, **kw)

    tiktok.request = dies_later  # type: ignore[method-assign]
    events = stream(tiktok)
    assert said(events) == ["m1", "end"] and events[-1].control.common.room_id == int(ROOM)
    assert len(tiktok.sockets) == 1


def test_a_room_that_goes_quiet_is_checked(stream, monkeypatch):
    monkeypatch.setattr(engine, "_QUIET_CHECK", -1.0)
    tiktok = TikTok([encode_push_frame(payload_type=FRAME_TYPE_HEARTBEAT)] * 3)
    answers = iter([True, True, False])
    request = tiktok.request

    def reply(method: str, url: str, **kw: Any) -> Reply:
        if "check_alive" in url:
            tiktok.alive = next(answers)
        return request(method, url, **kw)

    tiktok.request = reply  # type: ignore[method-assign]
    assert said(stream(tiktok)) == ["end"]


def test_following_an_ended_room_says_so_instead_of_waiting(stream):
    tiktok = TikTok()
    tiktok.alive = False
    with pytest.raises(NotLive, match="not LIVE"):
        stream(tiktok)
    assert tiktok.fetches == 0


def test_a_failed_check_does_not_mean_the_live_is_over(stream):
    tiktok = TikTok([frame(chat(1))], [frame(control(3))])
    tiktok.alive = AuthError("403")
    assert said(stream(tiktok)) == ["m1", "end"]


# --- limits and polling ---------------------------------------------------------------------


def test_limits_and_stop_end_the_stream_quietly(stream):
    assert said(stream(TikTok([frame(chat(1), chat(2), chat(3))]), max_events=2)) == ["m1", "m2"]
    got: list[LiveEvent] = []
    stream(TikTok([frame(chat(1), chat(2))] * 2), into=got, stop=lambda: len(got) >= 1)
    assert said(got) == ["m1"]


def test_initial_messages_can_be_left_out_and_do_not_come_back(stream):
    tiktok = TikTok([frame(chat(1), chat(2)), frame(control(3))], first=(chat(1),))
    assert said(stream(tiktok, include_initial=False)) == ["m2", "end"]


def test_polling_continues_until_the_live_ends(stream, monkeypatch):
    monkeypatch.setattr(engine.StreamState, "naps", lambda self, seconds: iter(()))
    tiktok = TikTok(first=(chat(1),), push="")
    tiktok.polls = [
        *(batch(chat(n), cursor=f"c{n}") for n in range(2, 16)),
        NetworkError("blip"),
        batch(chat(16), cursor="new"),  # the new handshake; the next poll still asks from c15
        batch(chat(16), cursor="c16"),
        batch(control(3)),
    ]
    assert said(stream(tiktok)) == [f"m{n}" for n in range(1, 17)] + ["end"]


def test_memory_stays_bounded(monkeypatch):
    monkeypatch.setattr(engine, "_SEEN_LIMIT", 100)
    state = engine.StreamState()
    for n in range(1, 1001):
        list(state.fresh([LiveEvent(msg_id=n)]))
    assert len(state._seen) == 100
    assert not list(state.fresh([LiveEvent(msg_id=1000)]))


def test_closing_the_client_ends_the_stream(monkeypatch):
    tiktok, retries = TikTok([frame(chat(1)), frame(chat(2))]), []
    cl = Client(signer=NoSigner(), warmup=False)
    monkeypatch.setattr(cl.http, "raw_request", tiktok.request)
    monkeypatch.setattr(cl.http, "ws_connect", lambda url, **_: tiktok.connect(SyncSocket, url))
    events = cl.stream_live_events(ROOM, on_reconnect=retries.append)
    assert next(events).chat.content == "m1"
    cl.close()
    assert list(events) == [] and retries == [] and tiktok.sockets[0].closed

    async def run() -> None:
        async def raw_request(*args: Any, **kwargs: Any) -> Reply:
            return again.request(*args, **kwargs)

        acl = AsyncClient(signer=NoSigner(), warmup=False)
        monkeypatch.setattr(acl.http, "raw_request", raw_request)
        monkeypatch.setattr(acl.http, "ws_connect", lambda url, **_: again.connect(AsyncSocket, url))
        stream = acl.stream_live_events(ROOM, on_reconnect=retries.append)
        assert (await anext(stream)).chat.content == "m1"
        await acl.close()
        assert [e async for e in stream] == [] and retries == [] and again.sockets[0].closed

    again = TikTok([frame(chat(1)), frame(chat(2))])
    asyncio.run(run())


# --- events and handlers --------------------------------------------------------------------


def test_new_event_types():
    follow = decode_base_proto_message(message("WebcastSocialMessage", 1, field_bytes(2, user("eve")), field_varint(4, 1)))
    share = decode_base_proto_message(message("WebcastSocialMessage", 2, field_bytes(2, user("eve")), field_varint(4, 3)))
    assert (follow.kind, follow.user.username, share.kind) == ("follow", "eve", "share")
    going, done = (decode_base_proto_message(rose(n, end=n == 2)) for n in (1, 2))
    assert (done.gift.name, done.gift.total_diamonds, done.user.username) == ("Rose", 5, "bob")
    assert not going.gift.is_final and done.gift.is_final
    unknown = decode_base_proto_message(message("WebcastSomethingNew", 3))
    assert unknown.kind == "other" and unknown.user.username == ""


def script() -> TikTok:
    return TikTok([frame(chat(1), rose(2, end=False), rose(3, end=True)), CurlError("reset", 56)], [frame(control(3))])


def test_handlers_sync(monkeypatch):
    monkeypatch.setattr(engine, "_MAX_DELAY", 0.0)
    tiktok, log = script(), []
    with Client(signer=NoSigner(), warmup=False) as cl:
        monkeypatch.setattr(cl.http, "raw_request", tiktok.request)
        monkeypatch.setattr(cl.http, "ws_connect", lambda url, **_: tiktok.connect(SyncSocket, url))
        live = cl.live_listener(ROOM)
        live.on("chat", "gift", "end")(lambda e: log.append(e.kind))
        live.on("all")(lambda e: log.append("*"))
        live.on("reconnect")(lambda r: log.append(f"retry{r.attempt}"))
        assert live.run() is True
        # One gift, although TikTok reported it twice.
        assert log == ["chat", "*", "*", "gift", "*", "retry1", "end", "*"]

        tiktok = script()
        live = cl.live_listener(ROOM)

        @live.on("chat")
        def quit_early(_event: LiveEvent) -> None:
            live.stop()

        assert live.run() is False
        with pytest.raises(ValueError, match="unknown event kind 'gifts'"):
            live.on("gifts")
        with pytest.raises(ValueError, match="choose from"):
            live.on()


def test_handlers_async(monkeypatch):
    monkeypatch.setattr(engine, "_MAX_DELAY", 0.0)
    tiktok, log = script(), []

    async def run() -> bool:
        async def raw_request(*args: Any, **kwargs: Any) -> Reply:
            return tiktok.request(*args, **kwargs)

        async with AsyncClient(signer=NoSigner(), warmup=False) as cl:
            monkeypatch.setattr(cl.http, "raw_request", raw_request)
            monkeypatch.setattr(cl.http, "ws_connect", lambda url, **_: tiktok.connect(AsyncSocket, url))
            live = cl.live_listener(ROOM)

            @live.on("chat", "reconnect")
            async def slow(event: Any) -> None:
                await asyncio.sleep(0)
                log.append(type(event).__name__)

            live.on("gift")(lambda e: log.append(e.gift.name))
            return await live.run()

    assert asyncio.run(run()) is True
    assert log == ["LiveEvent", "Rose", "LiveReconnect"]


# --- a real socket --------------------------------------------------------------------------


class DroppingServer(threading.Thread):
    """A tiny WebSocket server: each connection sends its frames, then hangs up without a goodbye."""

    def __init__(self, connections: list[list[bytes]]):
        super().__init__(daemon=True)
        self.connections, self.paths = connections, []
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.url = f"ws://127.0.0.1:{self.sock.getsockname()[1]}/"

    def run(self) -> None:
        for frames in self.connections:
            conn, _ = self.sock.accept()
            request = b""
            while b"\r\n\r\n" not in request:
                request += conn.recv(4096)
            lines = request.decode().split("\r\n")
            self.paths.append(lines[0])
            key = next(ln.split(": ", 1)[1] for ln in lines if ln.lower().startswith("sec-websocket-key"))
            accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
            conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                         b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            for data in frames:
                size = bytes([len(data)]) if len(data) < 126 else b"\x7e" + struct.pack("!H", len(data))
                conn.sendall(b"\x82" + size + data)
            time.sleep(0.05)
            conn.close()


@pytest.mark.parametrize("kind", ["sync", "async"])
def test_reconnects_over_a_real_socket(monkeypatch, kind):
    monkeypatch.setattr(engine, "_MAX_DELAY", 0.0)
    server = DroppingServer([
        [frame(chat(1), cursor="c1"), frame(chat(2), cursor="c2")],
        [frame(chat(2), chat(3), cursor="c3")],
        [frame(chat(4), control(3), cursor="c4")],
    ])
    server.start()
    tiktok = TikTok(push=server.url)

    async def run() -> list[LiveEvent]:
        async def raw_request(*args: Any, **kwargs: Any) -> Reply:
            return tiktok.request(*args, **kwargs)

        async with AsyncClient(signer=NoSigner(), warmup=False) as cl:
            monkeypatch.setattr(cl.http, "raw_request", raw_request)
            return [e async for e in cl.stream_live_events(ROOM, duration_s=10)]

    if kind == "async":
        events = asyncio.run(run())
    else:
        with Client(signer=NoSigner(), warmup=False) as cl:
            monkeypatch.setattr(cl.http, "raw_request", tiktok.request)
            events = list(cl.stream_live_events(ROOM, duration_s=10))
    assert said(events) == ["m1", "m2", "m3", "m4", "end"]
    assert ["cursor=c0&" in server.paths[0], "cursor=c2&" in server.paths[1], "cursor=c3&" in server.paths[2]] == [True] * 3


# --- command line ---------------------------------------------------------------------------


@pytest.mark.parametrize(("error", "words"), [
    (NotLive("@ada is not LIVE right now"), "@ada is not LIVE right now."),
    (LiveDisconnected("lost"), "could not get it back"),
])
def test_cli_watch_reports_problems(monkeypatch, capsys, error, words):
    class Fake:
        def __enter__(self) -> Fake:
            return self

        def __exit__(self, *_: Any) -> None:
            pass

        def stream_live_events(self, *_: Any, **__: Any) -> Any:
            raise error

    monkeypatch.setattr("tiktokrapi.cli._open_client", lambda *_: Fake())
    assert cli_main(["live", "--watch", "@ada"]) == 1
    assert words in capsys.readouterr().err


def test_cli_watch_output(monkeypatch, capsys):
    events = [decode_base_proto_message(m) for m in (chat(1), rose(2, end=False), rose(3, end=True), control(3))]

    class Fake:
        def __enter__(self) -> Fake:
            return self

        def __exit__(self, *_: Any) -> None:
            pass

        def stream_live_events(self, *_: Any, on_reconnect: Any, **__: Any) -> Any:
            on_reconnect(LiveReconnect(1, 1.0, OSError()))
            return iter(events)

    monkeypatch.setattr("tiktokrapi.cli._open_client", lambda *_: Fake())
    assert cli_main(["live", "--watch", "@ada"]) == 0
    out, err = capsys.readouterr()
    assert [ln.strip() for ln in out.splitlines()[-3:]] == ["@ada: m1", "GIFT @bob sent Rose ×5 (5 diamonds)", "The LIVE has ended."]
    assert "Reconnecting (try 1)" in err
    assert cli_main(["live", "--watch", "@ada", "--json"]) == 0
    rows = [json.loads(ln) for ln in capsys.readouterr().out.splitlines()]
    assert [r["type"] for r in rows] == ["chat", "gift", "gift", "end"] and rows[2]["gift"]["final"]
