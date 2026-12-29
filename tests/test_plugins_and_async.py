"""Unit tests for pluggable architecture (Plugin, ProxyPool, SessionStore, SignerProtocol),
AsyncClient, photo carousels, and WebVTT transcript extraction."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from tiktokrapi import (
    AsyncClient,
    Client,
    ClientSettings,
    FileSessionStore,
    MemorySessionStore,
    Plugin,
    ProxyPool,
)
from tiktokrapi.extractors import extract_video
from tiktokrapi.http import HttpClient
from tiktokrapi.mixins.feed import parse_webvtt_transcript


class _FakeSigner:
    ua = "FakeUA/1.0"

    def __init__(self):
        self.calls = 0
        self.closed = False

    def sign(self, url, *, body="", counters=None, ubcode=8):
        self.calls += 1
        return f"{url}&X-Bogus=B&X-Gnarly=G"

    def close(self):
        self.closed = True


class _FakeResp:
    def __init__(self, status_code=200, text='{"ok":1}'):
        self.status_code = status_code
        self.text = text
        self.content = text.encode()
        self.cookies = SimpleNamespace(jar=[])
        self.headers = {}

    def json(self):
        return json.loads(self.text)


def test_plugin_attach_hooks_and_detach():
    events = []

    class AuditPlugin(Plugin):
        def on_attach(self, client):
            events.append("attach")

        def on_detach(self, client):
            events.append("detach")

        def before_request(self, ctx):
            ctx.headers["X-Plugin"] = "yes"
            events.append(("before", ctx.path))

        def after_response(self, ctx, response):
            events.append(("after", response.status_code))

    signer = _FakeSigner()
    c = Client(signer=signer, warmup=False)
    plugin = AuditPlugin()
    seen_headers = {}

    def fake_send(method, url, headers, body):
        seen_headers.update(headers)
        return _FakeResp()

    c.http._send_once = fake_send
    c.use(plugin)
    c.http.request("/api/test/")
    assert seen_headers.get("X-Plugin") == "yes"
    assert events == ["attach", ("before", "/api/test/"), ("after", 200)]

    c.detach(plugin)
    assert events[-1] == "detach"
    seen_headers.clear()
    c.http.request("/api/test2/")
    assert "X-Plugin" not in seen_headers
    c.close()
    assert signer.closed is False  # externally supplied signer is not closed by Client


def test_proxy_pool_rotates_on_429_retry():
    pool = ProxyPool(["http://p1:8080", "http://p2:8080"], strategy="on_error")
    signer = _FakeSigner()
    hc = HttpClient({}, signer, proxy_pool=pool, max_retries=1, backoff_base=0.0)
    used_proxies = []
    responses = iter([_FakeResp(status_code=429, text="rate"), _FakeResp(text='{"ok":1}')])

    def fake_send(method, url, headers, body):
        used_proxies.append(hc.proxy)
        return next(responses)

    hc._send_once = fake_send
    out = hc.request("/api/test/")
    assert out == {"ok": 1}
    assert used_proxies == ["http://p1:8080", "http://p2:8080"]


def test_memory_and_file_session_stores(tmp_path):
    mem = MemorySessionStore(ClientSettings(cookies={"sessionid": "S1"}, device_id="123"))
    c = Client(signer=_FakeSigner(), store=mem, warmup=False)
    assert c.cookies["sessionid"] == "S1"
    assert c.device_id == "123"
    c.cookies["msToken"] = "M_NEW"
    c._persist_state()
    assert mem.load().cookies["msToken"] == "M_NEW"

    # Hot-swap to FileSessionStore and detach
    fstore = FileSessionStore(tmp_path / "store.json")
    c.set_store(fstore)
    c._persist_state()
    assert fstore.load().cookies["sessionid"] == "S1"
    c.set_store(None)
    c.close()


def test_hot_swap_signer():
    s1 = _FakeSigner()
    s2 = _FakeSigner()
    c = Client(signer=s1, warmup=False)
    c.http._send_once = lambda *a, **kw: _FakeResp()
    c.http.request("/api/a/")
    c.set_signer(s2)
    c.http.request("/api/b/")
    assert s1.calls == 1
    assert s2.calls == 1
    c.close()


def test_async_client_calls_and_iterators():
    class _StubClient:
        def __init__(self):
            self.closed = False

        def user_detail(self, *, unique_id):
            return {"unique_id": unique_id}

        def iter_user_posts(self, handle, *, amount=2):
            for i in range(amount):
                yield f"{handle}:{i}"

        def close(self):
            self.closed = True

    async def _run():
        stub = _StubClient()
        async with AsyncClient(_sync_client=stub) as ac:  # type: ignore[arg-type]
            u = await ac.user_detail(unique_id="khaby.lame")
            items = [x async for x in ac.iter_user_posts("@khaby.lame", amount=3)]
            return u, items, stub.closed

    u, items, was_closed_inside = asyncio.run(_run())
    assert u == {"unique_id": "khaby.lame"}
    assert items == ["@khaby.lame:0", "@khaby.lame:1", "@khaby.lame:2"]
    assert was_closed_inside is False


def test_photo_carousel_and_subtitle_extraction():
    v = extract_video({
        "id": "7661107451596410133",
        "desc": "slides",
        "createTime": 1790000000,
        "author": {"id": "1", "uniqueId": "picuser", "nickname": "Pic", "secUid": "MS4wLj"},
        "video": {
            "duration": 0,
            "subtitleInfos": [
                {
                    "LanguageID": "2",
                    "LanguageCodeName": "eng-US",
                    "Url": "https://cdn.example.com/sub.vtt",
                    "Format": "webvtt",
                    "Source": "ASR",
                }
            ],
        },
        "imagePost": {
            "title": "My Slides",
            "images": [
                {"imageURL": {"urlList": ["https://cdn.example.com/1.jpg"]}},
                {"imageURL": {"urlList": ["https://cdn.example.com/2.jpg"]}},
            ],
        },
    })
    assert v.is_photo is True
    assert v.images == ["https://cdn.example.com/1.jpg", "https://cdn.example.com/2.jpg"]
    assert v.image_title == "My Slides"
    assert v.url == "https://www.tiktok.com/@picuser/photo/7661107451596410133"
    assert v.video is not None and len(v.video.subtitles) == 1
    assert v.video.subtitles[0].language == "eng-US"


def test_parse_webvtt_transcript():
    raw = (
        "WEBVTT\n\n"
        "00:00:00.060 --> 00:00:03.560\n"
        "Best advice is do what you love.\n\n"
        "00:00:04.060 --> 00:00:05.780\n"
        "Always grow.\n"
    )
    assert parse_webvtt_transcript(raw) == "Best advice is do what you love. Always grow."


def test_proxy_pool_rejects_empty():
    with pytest.raises(ValueError):
        ProxyPool([])
