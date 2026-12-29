"""Foundation hardening tests: defensive models, TTLCache, safe pagination,
transport 5xx/network retries, exception recovery, Signer auto-restart/HttpSigner,
caption tag extraction, auth persistence/TOTP, and AsyncClient concurrency."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from curl_cffi import CurlError

from tiktokrapi import (
    ActionResult,
    AsyncClient,
    Client,
    ClientSettings,
    DebugRecorderPlugin,
    DeviceProfile,
    HttpSigner,
    MemorySessionStore,
    Plugin,
    ProxyPool,
    RateLimiterPlugin,
    TTLCache,
    exceptions,
    extract_caption_tags,
)
from tiktokrapi.auth.http_login import http_login
from tiktokrapi.config import UA
from tiktokrapi.extractors import (
    extract_comment,
    extract_hashtag_detail,
    extract_user,
    extract_video,
)
from tiktokrapi.http import HttpClient
from tiktokrapi.im_proto import (
    CMD_SEND_MESSAGE,
    decode_response_envelope,
    field_bytes,
    field_str,
    field_varint,
)
from tiktokrapi.mixins.comment import CommentMixin
from tiktokrapi.mixins.interact import InteractMixin
from tiktokrapi.mixins.search import SearchMixin
from tiktokrapi.mixins.upload import _extract_tags
from tiktokrapi.mixins.user import UserMixin
from tiktokrapi.pagination import paginate, paginate_dual_cursor
from tiktokrapi.signer import NodeSigner, Signer
from tiktokrapi.types import User, Video

FIXTURES = Path(__file__).parent / "fixtures" / "drift_payloads.json"


class _FakeSigner:
    ua = "FakeUA/1.0"

    def sign(self, url, *, body="", counters=None, ubcode=8):
        return f"{url}&X-Bogus=B&X-Gnarly=G"

    def close(self):
        pass


class _FakeResp:
    def __init__(self, status_code=200, text='{"ok":1}', headers=None, content=None):
        self.status_code = status_code
        self.text = text
        self.content = content if content is not None else (text.encode() if isinstance(text, str) else b"")
        self.cookies = SimpleNamespace(jar=[])
        self.headers = headers or {}
        self.closed = False

    def json(self):
        return json.loads(self.text)

    def iter_content(self, chunk_size=65536):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i : i + chunk_size]

    def close(self):
        self.closed = True


# --- 1. Defensive Pydantic models & golden drift fixtures -----------------------------------


def test_drift_fixtures_extract_without_validation_error():
    data = json.loads(FIXTURES.read_text())

    user = extract_user(data["user_detail_messy"]["userInfo"])
    assert user.id == "6727580142594638850"
    assert user.nickname == ""
    assert user.signature == ""
    assert user.bio_link == "https://example.com/bio"
    assert user.verified is True
    assert user.avatar_thumb == "https://cdn.example.com/avatar.jpg"
    assert user.stats is not None
    assert user.stats.follower_count == 162_900_000
    assert user.stats.heart_count == 2_500_000_000

    video = extract_video(data["video_drift_deleted_author"])
    assert video.id == "7721813467463978271"
    assert video.desc == ""
    assert video.author.unique_id == ""
    assert video.video is not None and video.video.width == 1080 and video.video.duration == 0
    assert video.stats is not None and video.stats.play_count == 987654
    assert video.hashtags == []
    assert video.is_pinned is True
    assert video.location_created == "US"

    comment = extract_comment(data["comment_deleted_user"])
    assert comment.cid == "99887766"
    assert comment.text == ""
    assert comment.aweme_id == "7721813467463978271"
    assert comment.digg_count == 12
    assert comment.user is None
    assert comment.created_at is not None and comment.created_at.year == 2026

    tag = extract_hashtag_detail(data["hashtag_detail_v2"])
    assert tag.hashtag.id == "42164"
    assert tag.hashtag.name == "fyp"
    assert tag.stats.video_count == 987_654_321
    assert tag.stats.view_count == 123_456_789_012


def test_action_result_from_raw():
    ok = ActionResult.from_raw({"status_code": 0, "status_msg": ""})
    assert ok.ok is True and ok.status_code == 0

    rejected = ActionResult.from_raw({"statusCode": "10222", "statusMsg": "Action blocked"})
    assert rejected.ok is False and rejected.status_code == 10222
    assert rejected.status_msg == "Action blocked"


# --- 2. Bounded TTLCache --------------------------------------------------------------------


def test_ttl_cache_eviction_and_expiry():
    cache: TTLCache[str, int] = TTLCache(maxsize=2, ttl=0.05)
    cache.set("a", 1)
    cache.set("b", 2)
    assert cache.get("a") == 1  # refreshes LRU order so "b" is oldest
    cache.set("c", 3)
    assert "b" not in cache
    assert cache.get("a") == 1 and cache.get("c") == 3

    time.sleep(0.06)
    assert cache.get("a") is None
    assert len(cache) == 0


# --- 3. Safe pagination guards & new iter_* methods -----------------------------------------


def test_paginate_stuck_cursor_dedupe_and_max_pages():
    # Stuck cursor (always returns cursor=0 with has_more=True) must terminate cleanly
    calls = 0

    def stuck_fetch(cur):
        nonlocal calls
        calls += 1
        return (["a", "b"], 0, True)

    assert list(paginate(stuck_fetch, key=lambda x: x)) == ["a", "b"]
    assert calls == 1

    # Overlapping pages are deduplicated and respect max_pages
    pages = [
        (["1", "2"], 10, True),
        (["2", "3"], 20, True),
        (["3", "4"], 30, False),
    ]
    idx = 0

    def overlap_fetch(cur):
        nonlocal idx
        out = pages[idx]
        idx += 1
        return out

    assert list(paginate(overlap_fetch, max_pages=2, key=lambda x: x)) == ["1", "2", "3"]


def test_paginate_dual_cursor_and_new_iterators():
    pages = [
        ([User(id="1", uniqueId="a"), User(id="2", uniqueId="b")], 10, 20, True),
        ([User(id="2", uniqueId="b"), User(id="3", uniqueId="c")], 20, 30, False),
    ]
    idx = 0

    def fetch(mn, mx):
        nonlocal idx
        out = pages[idx]
        idx += 1
        return out

    users = list(paginate_dual_cursor(fetch, key=lambda u: u.id))
    assert [u.id for u in users] == ["1", "2", "3"]

    class _Dummy(UserMixin, SearchMixin, CommentMixin):
        def user_followers(self, sec_uid, *, count=30, min_cursor=0, max_cursor=0):
            return ([User(id="10", uniqueId="f1")], 1, 2, False)

        def user_liked(self, sec_uid, *, count=30, cursor=0):
            return ([Video(id="v1")], 1, False)

        def search_users_typed(self, keyword, *, cursor=0, count=12):
            return ([User(id="u1", uniqueId="s1")], 1, False)

        def comment_replies(self, aweme_id, comment_id, *, count=20, cursor=0):
            return ([extract_comment({"cid": "c1", "text": "hi", "aweme_id": aweme_id})], 1, False)

    d = _Dummy()
    assert [u.id for u in d.iter_user_followers("MS4wLj_X")] == ["10"]
    assert [v.id for v in d.iter_user_liked("MS4wLj_X")] == ["v1"]
    assert [u.id for u in d.iter_search_users("test")] == ["u1"]
    assert [c.cid for c in d.iter_comment_replies("123", "c0")] == ["c1"]


# --- 4. Transport retries, error mapping, streaming download, plugins -----------------------


def test_http_retries_5xx_and_curl_errors_with_proxy_rotation():
    pool = ProxyPool(["http://p1:8080", "http://p2:8080", "http://p3:8080"], strategy="on_error")
    hc = HttpClient({}, _FakeSigner(), proxy_pool=pool, max_retries=2, backoff_base=0.0)
    used_proxies = []
    outcomes = iter([
        CurlError("connection reset"),
        _FakeResp(status_code=503, text="bad gateway"),
        _FakeResp(status_code=200, text='{"ok":42}'),
    ])

    def fake_send(method, url, headers, body):
        used_proxies.append(hc.proxy)
        nxt = next(outcomes)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    hc._send_once = fake_send
    assert hc.request("/api/test/") == {"ok": 42}
    assert used_proxies == ["http://p1:8080", "http://p2:8080", "http://p3:8080"]


def test_http_exhausted_5xx_and_captcha_and_handle_exception():
    hc = HttpClient({}, _FakeSigner(), max_retries=0, backoff_base=0.0)
    hc._send_once = lambda *a, **kw: _FakeResp(status_code=502, text="err")
    with pytest.raises(exceptions.NetworkError):
        hc.request("/api/test/")

    hc._send_once = lambda *a, **kw: _FakeResp(
        status_code=200, text='{"verify_center_decision_conf":"{}"}'
    )
    with pytest.raises(exceptions.CaptchaRequired):
        hc.request("/api/test/")

    # instagrapi-style handle_exception recovers from AuthError and retries
    recovered = []
    responses = iter([
        _FakeResp(status_code=401, text="expired"),
        _FakeResp(status_code=200, text='{"recovered":true}'),
    ])

    def recover(ctx, exc):
        recovered.append(type(exc).__name__)
        hc.cookies["sessionid"] = "FRESH"
        return isinstance(exc, exceptions.AuthError)

    hc2 = HttpClient({}, _FakeSigner(), handle_exception=recover)
    hc2._send_once = lambda *a, **kw: next(responses)
    assert hc2.request("/api/me/") == {"recovered": True}
    assert recovered == ["AuthError"]

    # Plugin.handle_exception recovery hook also retries and caps runaway loops
    class _RecoveryPlugin(Plugin):
        def __init__(self):
            self.calls = 0

        def handle_exception(self, ctx, exc):
            self.calls += 1
            return True

    rp = _RecoveryPlugin()
    hc3 = HttpClient({}, _FakeSigner())
    hc3.attach_plugin(rp)
    hc3._send_once = lambda *a, **kw: _FakeResp(status_code=401, text="still dead")
    with pytest.raises(exceptions.AuthError):
        hc3.request("/api/me/")
    assert rp.calls == 2  # capped at MAX_HANDLER_RETRIES


def test_proxy_pool_sticky_when_authenticated():
    pool = ProxyPool(
        ["http://p1:8080", "http://p2:8080"],
        strategy="round_robin",
        sticky_when_authenticated=True,
    )
    assert pool.for_request(authenticated=True) == "http://p1:8080"
    assert pool.for_request(authenticated=True) == "http://p1:8080"
    assert pool.for_request(authenticated=False) == "http://p2:8080"


def test_debug_recorder_and_rate_limiter_plugins():
    rec = DebugRecorderPlugin(max_entries=2)
    limiter = RateLimiterPlugin(requests_per_minute=6000, burst=2)
    c = Client(signer=_FakeSigner(), plugins=[rec, limiter], warmup=False)
    c.http._send_once = lambda *a, **kw: _FakeResp(text='{"n":1}')
    c.http.request("/api/a/")
    c.http.request("/api/b/")
    c.http.request("/api/c/")
    assert len(rec.records) == 2
    assert [r.path for r in rec.records] == ["/api/b/", "/api/c/"]
    assert rec.last is not None and rec.last.status_code == 200
    c.close()


def test_stream_to_file_atomic_and_validation(tmp_path):
    hc = HttpClient({}, _FakeSigner())
    mp4_bytes = b"\x00\x00\x00\x18ftypmp42" + b"X" * 1024
    hc.raw_request = lambda *a, **kw: _FakeResp(
        status_code=200,
        content=mp4_bytes,
        headers={"Content-Length": str(len(mp4_bytes))},
    )
    progress = []
    dest = tmp_path / "clip.mp4"
    written, _ = hc.stream_to_file(
        "https://cdn.example.com/clip.mp4",
        dest,
        chunk_size=256,
        progress_callback=lambda done, total: progress.append((done, total)),
        validator=lambda head: b"ftyp" in head[:64],
    )
    assert written == len(mp4_bytes)
    assert dest.read_bytes() == mp4_bytes
    assert progress[-1] == (len(mp4_bytes), len(mp4_bytes))

    # Invalid payload raises InvalidResponse and leaves no partial file behind
    hc.raw_request = lambda *a, **kw: _FakeResp(status_code=200, content=b"<html>not mp4</html>")
    bad_dest = tmp_path / "bad.mp4"
    with pytest.raises(exceptions.InvalidResponse):
        hc.stream_to_file(
            "https://cdn.example.com/bad.mp4",
            bad_dest,
            validator=lambda head: b"ftyp" in head[:64],
        )
    assert not bad_dest.exists()
    assert not list(tmp_path.glob(".dl_*"))


def test_private_account_exception_on_user_detail():
    c = Client(signer=_FakeSigner(), warmup=False)
    c.http._send_once = lambda *a, **kw: _FakeResp(
        text='{"statusCode": 10222, "statusMsg": "This account is private"}'
    )
    with pytest.raises(exceptions.PrivateAccount):
        c.user_detail(unique_id="secret_user")
    c.close()


# --- 5. Signer auto-restart, dynamic counters & HttpSigner ----------------------------------


def test_signer_dynamic_counters_and_auto_restart():
    # Pure-Python default Signer increments counters on every call
    py_signer = Signer(UA)
    try:
        py_before = py_signer._counters["totalFetchRequests"]
        signed = py_signer.sign("https://www.tiktok.com/api/test/?aid=1988&msToken=X")
        assert "X-Bogus=" in signed and "X-Gnarly=" in signed
        assert py_signer._counters["totalFetchRequests"] == py_before + 1
    finally:
        py_signer.close()

    # Optional NodeSigner subprocess auto-restart (only when local JS bundles are present)
    import shutil

    signer_dir = Path(__file__).resolve().parent.parent / "tiktokrapi" / "signer"
    if not (
        (signer_dir / "xbogus.js").is_file()
        and (signer_dir / "xgnarly" / "encode.js").is_file()
        and shutil.which("node")
    ):
        return

    s = NodeSigner(UA, rpc_timeout=5.0, auto_restart=True)
    try:
        before = s._counters["totalFetchRequests"]
        u1 = s.sign("https://www.tiktok.com/api/test/?aid=1988&msToken=X")
        assert "X-Bogus=" in u1 and "X-Gnarly=" in u1
        assert s._counters["totalFetchRequests"] == before + 1

        # Simulate subprocess crash and verify transparent auto-restart
        assert s._proc is not None
        old_pid = s._proc.pid
        s._proc.kill()
        s._proc.wait(timeout=2.0)

        u2 = s.sign("https://www.tiktok.com/api/test/?aid=1988&msToken=X")
        assert "X-Bogus=" in u2
        assert s._proc is not None and s._proc.pid != old_pid
    finally:
        s.close()


def test_http_signer_roundtrip():
    hs = HttpSigner("http://signer.local/sign", ua="UA/1")
    seen = {}

    def fake_post(url, *, data, headers, timeout):
        seen["url"] = url
        seen["payload"] = json.loads(data)
        seen["headers"] = headers
        return _FakeResp(text='{"signedUrl":"https://t.co/?a=1&X-Bogus=B&X-Gnarly=G"}')

    hs._session.post = fake_post
    out = hs.sign("https://t.co/?a=1", body="hello")
    assert out.endswith("X-Gnarly=G")
    assert seen["payload"]["ua"] == "UA/1"
    assert seen["payload"]["body"] == "hello"
    hs.close()


# --- 6. Caption tag extraction, action checks, auth persistence & TOTP, IM body_fields ------


def test_extract_caption_tags_utf16_offsets_and_mentions():
    assert _extract_tags is extract_caption_tags
    caption = "🔥 #fyp hello @alice.test #coding!"
    tags = extract_caption_tags(
        caption,
        resolve_user=lambda handle: User(
            id="42", uniqueId=handle, nickname="Alice", secUid="MS4wLj_ALICE"
        ),
    )
    # 🔥 occupies 2 UTF-16 code units, space is 1 -> #fyp starts at 3, ends at 7
    assert tags[0] == {
        "start": 3,
        "end": 7,
        "type": 1,
        "hashtag_name": "fyp",
        "is_commerce": False,
    }
    assert tags[1]["type"] == 0
    assert tags[1]["user_id"] == "42"
    assert tags[1]["sec_uid"] == "MS4wLj_ALICE"
    assert tags[2]["hashtag_name"] == "coding"


def test_interact_ergonomics_and_action_blocked():
    calls = []

    class _FakeInteractClient(InteractMixin):
        def resolve_video_id(self, val):
            return "7721813467463978271"

        def user_detail(self, *, unique_id=None, sec_uid=None):
            return User(id="55", uniqueId=unique_id or "u", nickname="U", secUid="MS4wLj_55")

        def video_info(self, vid):
            return Video(id=vid, author=User(id="55", uniqueId="u", secUid="MS4wLj_55"))

        class http:  # noqa: N801
            @staticmethod
            def request(path, *, method="GET", params=None, **_):
                calls.append((path, params))
                if path == "/api/commit/item/digg/":
                    return {"status_code": 10004, "status_msg": "Too fast"}
                return {"status_code": 0}

    ic = _FakeInteractClient()
    ic.follow("@khaby.lame", check=True)
    assert calls[-1][1]["user_id"] == "55"
    assert calls[-1][1]["sec_user_id"] == "MS4wLj_55"

    ic.favorite("https://www.tiktok.com/@u/video/7721813467463978271", check=True)
    assert calls[-1][1]["secUid"] == "MS4wLj_55"

    with pytest.raises(exceptions.ActionBlocked) as exc_info:
        ic.like("https://www.tiktok.com/@u/video/7721813467463978271", check=True)
    assert exc_info.value.status_code == 10004


def test_http_login_persists_to_session_store_and_handles_totp(monkeypatch):
    store = MemorySessionStore()
    c = Client(signer=_FakeSigner(), store=store, warmup=False)

    monkeypatch.setattr("tiktokrapi.auth.http_login._ensure_login_warmup", lambda cl: None)
    monkeypatch.setattr(
        "tiktokrapi.auth.http_login.discover_passport_region",
        lambda cl, ident, *, region_type: "login-us.www.tiktok.com",
    )

    idv_conf = json.dumps({
        "passport_ticket": "PPT_TOTP_1",
        "extra": [{"type": 14, "info": "Authenticator"}],
    })
    post_calls = []

    def fake_session_post(url, *, data, headers, timeout):
        post_calls.append(url)
        if "/passport/totp/verify_without_login/" in url:
            return _FakeResp(text='{"message":"success","data":{"ticket":"VERIFIED_TOTP"}}')
        if "passport_ticket=VERIFIED_TOTP" in url:
            r = _FakeResp(text='{"message":"success","data":{"user_id_str":"123"}}')
            r.cookies = SimpleNamespace(jar=[SimpleNamespace(name="sessionid", value="SID_OK")])
            return r
        return _FakeResp(
            text='{"message":"error","data":{"error_code":2135,"description":"2FA required"}}',
            headers={"x-tt-verify-idv-decision-conf": idv_conf},
        )

    c.http.session.post = fake_session_post
    res = http_login(c, "user@example.com", "secret", totp_code_handler=lambda ch: "123456")
    assert res["user_id_str"] == "123"
    saved = store.load()
    assert saved is not None
    assert saved.cookies["sessionid"] == "SID_OK"
    c.close()


def test_is_session_valid_and_device_presets_and_im_body_fields():
    c = Client(signer=_FakeSigner(), warmup=False)
    assert c.is_session_valid() is False
    c.cookies["sessionid"] = "SID"
    c.http.cookies["sessionid"] = "SID"
    c.http._send_once = lambda *a, **kw: _FakeResp(
        text='{"message":"success","data":{"user_id":"99"}}'
    )
    assert c.is_session_valid() is True
    c.close()

    for prof in (
        DeviceProfile.desktop_windows(),
        DeviceProfile.desktop_linux(),
        DeviceProfile.mobile_ios(),
    ):
        assert prof.ua and prof.os and prof.browser_platform

    # Generic IMResponse body_fields populated for non-combo commands (e.g. cmd=100)
    send_body = field_varint(1, 987654321) + field_varint(2, 0)
    resp_body = field_bytes(CMD_SEND_MESSAGE, send_body)
    wire = (
        field_varint(1, CMD_SEND_MESSAGE)
        + field_varint(2, 10002)
        + field_varint(3, 0)
        + field_bytes(6, resp_body)
        + field_str(7, "log-send")
    )
    parsed = decode_response_envelope(wire)
    assert parsed.cmd == CMD_SEND_MESSAGE
    assert CMD_SEND_MESSAGE in parsed.body_fields
    assert parsed.body_fields[CMD_SEND_MESSAGE] == [send_body]

    s = ClientSettings(im_host="im-api-va.tiktok.com")
    assert s.im_host == "im-api-va.tiktok.com"


# --- 7. AsyncClient non-blocking create & concurrency lock ----------------------------------


def test_async_client_create_and_serialized_concurrency():
    active = 0
    max_concurrent = 0

    class _SlowStub:
        def fetch(self, n):
            nonlocal active, max_concurrent
            active += 1
            max_concurrent = max(max_concurrent, active)
            time.sleep(0.02)
            active -= 1
            return n * 2

        def close(self):
            pass

    async def _run():
        async with AsyncClient(_sync_client=_SlowStub()) as ac:  # type: ignore[arg-type]
            results = await asyncio.gather(*(ac.fetch(i) for i in range(4)))
        # Non-blocking AsyncClient.create()
        ac2 = await AsyncClient.create(signer=_FakeSigner(), warmup=False)
        await ac2.close()
        return results

    assert asyncio.run(_run()) == [0, 2, 4, 6]
    assert max_concurrent == 1
