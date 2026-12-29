"""Unit tests for Step 2 architecture: Sans-I/O endpoints, composable sync/async
services (`ServiceRegistry` / `AsyncServiceRegistry`), native `AsyncHttpClient`,
`async_paginate`, and native `AsyncClient`."""
from __future__ import annotations

import asyncio
import inspect
import json
from types import SimpleNamespace

import pytest
from curl_cffi import CurlError

from tiktokrapi import (
    AsyncClient,
    AsyncHttpClient,
    AsyncServiceRegistry,
    Client,
    ClientSettings,
    MemorySessionStore,
    Plugin,
    ProxyPool,
    ServiceRegistry,
    exceptions,
)
from tiktokrapi.endpoints import comments as ep_comments
from tiktokrapi.endpoints import discovery as ep_discovery
from tiktokrapi.endpoints import feeds as ep_feeds
from tiktokrapi.endpoints import interact as ep_interact
from tiktokrapi.endpoints import users as ep_users
from tiktokrapi.http import HttpClient
from tiktokrapi.im_proto import (
    CMD_GET_MESSAGES_BY_USER_COMBO,
    field_bytes,
    field_str,
    field_varint,
)
from tiktokrapi.pagination import async_paginate, async_paginate_dual_cursor
from tiktokrapi.services import AsyncUserService, UserService
from tiktokrapi.types import User


class _FakeSigner:
    ua = "FakeUA/1.0"

    def __init__(self):
        self.calls = 0

    def sign(self, url, *, body="", counters=None, ubcode=8):
        self.calls += 1
        return f"{url}&X-Bogus=B&X-Gnarly=G"

    def close(self):
        pass


class _NativeAsyncSigner(_FakeSigner):
    def __init__(self):
        super().__init__()
        self.async_calls = 0

    async def asign(self, url, *, body="", counters=None, ubcode=8):
        self.async_calls += 1
        return f"{url}&X-Bogus=AB&X-Gnarly=AG"


class _FakeResp:
    def __init__(self, status_code=200, text='{"ok":1}', headers=None, content=None, set_cookies=None):
        self.status_code = status_code
        self.text = text
        self.content = content if content is not None else text.encode()
        jar = [SimpleNamespace(name=k, value=v) for k, v in (set_cookies or {}).items()]
        self.cookies = SimpleNamespace(jar=jar)
        self.headers = headers or {}
        self.closed = False

    def json(self):
        return json.loads(self.text)

    async def aiter_content(self, chunk_size=65536):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i : i + chunk_size]

    async def aclose(self):
        self.closed = True


# --- 1. Pure Sans-I/O Endpoint Specs (zero HTTP, zero mocks) --------------------------------


def test_sans_io_endpoint_specs_and_parsers():
    u_spec = ep_users.build_user_detail(unique_id="@khaby.lame")
    assert u_spec.path == "/api/user/detail/"
    assert u_spec.params == {"uniqueId": "khaby.lame"}

    v_spec = ep_feeds.build_video_info("7721813467463978271")
    assert v_spec.path == "/api/item/detail/"
    assert v_spec.params == {"itemId": "7721813467463978271"}

    c_spec = ep_comments.build_comment_publish("123", "hello", reply_id="99")
    assert c_spec.method == "POST"
    assert c_spec.params == {"aweme_id": "123", "text": "hello", "reply_id": "99"}

    i_spec = ep_interact.build_follow_user(user_id="1", sec_user_id="MS4wLj_X", action_type=1)
    assert i_spec.method == "POST"
    assert i_spec.params["action_type"] == 1

    h_spec = ep_discovery.build_hashtag_detail("#fyp")
    assert h_spec.params == {"challengeName": "fyp"}

    parsed_tag = ep_discovery.parse_hashtag_info(
        {
            "challengeInfo": {
                "challenge": {"id": "42", "title": "fyp"},
                "statsV2": {"videoCount": "100", "viewCount": "5000"},
            }
        },
        name="fyp",
    )
    assert parsed_tag.hashtag.id == "42"
    assert parsed_tag.stats.view_count == 5000


# --- 2. Composable Sync ServiceRegistry & Standalone Service Injection ----------------------


def test_client_services_registry_and_standalone_user_service():
    # Standalone dependency-injected UserService works with zero Client or Node signer
    hc = HttpClient({}, _FakeSigner(), device_id="7000000000000000001")
    seen_urls: list[str] = []

    def fake_send(method, url, headers, body):
        seen_urls.append(url)
        if "/api/user/detail/" in url:
            return _FakeResp(
                text=json.dumps({
                    "userInfo": {
                        "user": {
                            "id": "10",
                            "uniqueId": "khaby.lame",
                            "nickname": "Khaby",
                            "secUid": "MS4wLj_KHABY",
                        }
                    }
                })
            )
        if "/api/post/item_list/" in url:
            return _FakeResp(text="")  # triggers token reject -> retry -> SignatureError -> fallback!
        if "/api/creator/item_list/" in url:
            return _FakeResp(
                text=json.dumps({
                    "itemList": [
                        {
                            "id": "7721813467463978271",
                            "desc": "via service fallback",
                            "createTime": 1797874809,
                            "author": {
                                "id": "10",
                                "uniqueId": "khaby.lame",
                                "nickname": "Khaby",
                                "secUid": "MS4wLj_KHABY",
                            },
                        }
                    ],
                    "hasMore": False,
                })
            )
        return _FakeResp()

    hc._send_once = fake_send
    users = UserService(hc)
    videos, cursor, has_more = users.posts("@khaby.lame", count=5)
    assert len(videos) == 1
    assert videos[0].desc == "via service fallback"
    assert cursor == 1797874809 * 1000
    assert has_more is False
    assert any("device_id=7000000000000000001" in u for u in seen_urls)
    # Second resolve hits bounded sec_uid_cache (no extra user_detail request)
    assert users.resolve_sec_uid("khaby.lame") == "MS4wLj_KHABY"
    hc.close()

    # Client exposes symmetric ServiceRegistry sharing the exact same sec_uid_cache
    c = Client(signer=_FakeSigner(), warmup=False)
    assert isinstance(c.services, ServiceRegistry)
    assert c._sec_uid_cache is c.services.users.sec_uid_cache
    c.close()


# --- 3. Native AsyncHttpClient (retries, async plugins, singleflight refresh, streaming) ----


def test_async_http_retries_async_plugins_and_singleflight_refresh():
    async def _run():
        pool = ProxyPool(["http://p1:8080", "http://p2:8080"], strategy="on_error")
        signer = _NativeAsyncSigner()
        events: list[str] = []

        class _AsyncPlugin(Plugin):
            async def before_request(self, ctx):
                ctx.headers["X-Async-Plugin"] = "1"
                events.append(f"before:{ctx.path}")

            async def after_response(self, ctx, response):
                events.append(f"after:{response.status_code}")

            async def handle_exception(self, ctx, exc):
                if isinstance(exc, exceptions.AuthError):
                    events.append("recover:auth")
                    ahc.cookies["sessionid"] = "RECOVERED"
                    return True
                return False

        ahc = AsyncHttpClient(
            {"msToken": "OLD"},
            signer,
            proxy_pool=pool,
            max_retries=1,
            backoff_base=0.0,
        )
        ahc.attach_plugin(_AsyncPlugin())

        outcomes = iter([
            CurlError("reset"),
            _FakeResp(status_code=401, text="expired"),
            _FakeResp(status_code=200, text='{"ok":7}', set_cookies={"msToken": "NEW_MS"}),
        ])
        seen_proxies: list[str | None] = []

        async def fake_send(method, url, headers, body):
            assert headers.get("X-Async-Plugin") == "1"
            seen_proxies.append(ahc.proxy)
            nxt = next(outcomes)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt

        ahc._send_once = fake_send
        out = await ahc.request("/api/test/")
        assert out == {"ok": 7}
        assert ahc.ms_token == "NEW_MS"
        assert signer.async_calls == 3  # used native `asign()`
        assert seen_proxies[0] == "http://p1:8080"
        assert seen_proxies[1] == "http://p2:8080"
        assert "recover:auth" in events

        # Singleflight refresh on token reject (200 + empty body)
        refreshes = 0

        async def do_refresh():
            nonlocal refreshes
            refreshes += 1
            ahc.cookies["msToken"] = "WARM_MS"

        ahc._on_refresh = do_refresh
        reject_seq = iter([_FakeResp(text=""), _FakeResp(text='{"ok":99}')])

        async def fake_send2(method, url, headers, body):
            return next(reject_seq)

        ahc._send_once = fake_send2
        assert await ahc.request("/api/refresh/") == {"ok": 99}
        assert refreshes == 1
        assert ahc.ms_token == "WARM_MS"
        await ahc.aclose()

    asyncio.run(_run())


def test_async_http_stream_to_file_and_async_pagination(tmp_path):
    async def _run():
        ahc = AsyncHttpClient({}, _FakeSigner())
        mp4 = b"\x00\x00\x00\x18ftypmp42" + b"Z" * 512

        async def fake_raw(*a, **kw):
            return _FakeResp(
                status_code=200,
                content=mp4,
                headers={"Content-Length": str(len(mp4))},
            )

        ahc.raw_request = fake_raw  # type: ignore[method-assign]
        ticks: list[tuple[int, int | None]] = []

        async def on_prog(done, total):
            ticks.append((done, total))

        dest = tmp_path / "async_clip.mp4"
        written, _ = await ahc.stream_to_file(
            "https://cdn.example.com/a.mp4",
            dest,
            chunk_size=128,
            progress_callback=on_prog,
            validator=lambda head: b"ftyp" in head[:64],
        )
        assert written == len(mp4)
        assert dest.read_bytes() == mp4
        assert ticks[-1] == (len(mp4), len(mp4))
        await ahc.aclose()

        # async_paginate: deduplication + stuck-cursor termination
        pages = [(["a", "b"], 10, True), (["b", "c"], 10, True)]
        idx = 0

        async def fetch(cur):
            nonlocal idx
            out = pages[idx]
            idx += 1
            return out

        items = [x async for x in async_paginate(fetch, key=lambda x: x)]
        assert items == ["a", "b", "c"]

        # async_paginate_dual_cursor
        dual = [
            ([User(id="1"), User(id="2")], 5, 10, True),
            ([User(id="2"), User(id="3")], 10, 15, False),
        ]
        d_idx = 0

        async def dfetch(mn, mx):
            nonlocal d_idx
            out = dual[d_idx]
            d_idx += 1
            return out

        users = [u.id async for u in async_paginate_dual_cursor(dfetch, key=lambda u: u.id)]
        assert users == ["1", "2", "3"]

    asyncio.run(_run())


# --- 4. Native AsyncClient End-to-End (services, iterators, IM, sessionid login) ------------


def test_native_async_client_services_iterators_im_and_sessionid_login():
    # Confirm real runtime method signatures (not hidden behind __getattr__)
    sig = inspect.signature(AsyncClient.user_detail)
    assert "unique_id" in sig.parameters and "sec_uid" in sig.parameters

    async def _run():
        store = MemorySessionStore()
        async with await AsyncClient.create(
            signer=_NativeAsyncSigner(),
            store=store,
            im_host="im-api-va.tiktok.com",
            warmup=False,
        ) as ac:
            assert isinstance(ac.http, AsyncHttpClient)
            assert isinstance(ac.services, AsyncServiceRegistry)
            assert isinstance(ac.services.users, AsyncUserService)

            post_calls = 0

            async def fake_send(method, url, headers, body):
                nonlocal post_calls
                if "/api/user/detail/" in url:
                    return _FakeResp(
                        text=json.dumps({
                            "userInfo": {
                                "user": {
                                    "id": "77",
                                    "uniqueId": "async_user",
                                    "nickname": "Async",
                                    "secUid": "MS4wLj_ASYNC",
                                }
                            }
                        })
                    )
                if "/api/post/item_list/" in url:
                    post_calls += 1
                    if post_calls == 1:
                        return _FakeResp(
                            text=json.dumps({
                                "itemList": [
                                    {"id": "101", "desc": "p1", "author": {"uniqueId": "async_user"}},
                                    {"id": "102", "desc": "p2", "author": {"uniqueId": "async_user"}},
                                ],
                                "cursor": 2,
                                "hasMore": True,
                            })
                        )
                    return _FakeResp(
                        text=json.dumps({
                            "itemList": [
                                {"id": "102", "desc": "p2 dup", "author": {"uniqueId": "async_user"}},
                                {"id": "103", "desc": "p3", "author": {"uniqueId": "async_user"}},
                            ],
                            "cursor": 3,
                            "hasMore": False,
                        })
                    )
                if "/api/challenge/detail/" in url:
                    return _FakeResp(
                        text=json.dumps({
                            "challengeInfo": {
                                "challenge": {"id": "900", "title": "python"},
                                "statsV2": {"videoCount": "55", "viewCount": "9000"},
                            }
                        })
                    )
                if "/api/commit/item/digg/" in url:
                    return _FakeResp(text='{"status_code": 10004, "status_msg": "blocked"}')
                if "/passport/web/account/info/" in url:
                    return _FakeResp(
                        text='{"message":"success","data":{"user_id":"77","sec_user_id":"MS4wLj_ASYNC"}}'
                    )
                return _FakeResp()

            ac.http._send_once = fake_send

            # Native async user_detail + iter_user_posts with deduplication
            u = await ac.user_detail(unique_id="async_user")
            assert u.sec_uid == "MS4wLj_ASYNC"

            vids = [v.id async for v in ac.iter_user_posts("@async_user")]
            assert vids == ["101", "102", "103"]

            # Typed hashtag_info
            tag = await ac.hashtag_info("#python")
            assert tag.hashtag.id == "900" and tag.stats.view_count == 9000

            # ActionBlocked via check=True
            with pytest.raises(exceptions.ActionBlocked):
                await ac.like("7721813467463978271", check=True)

            # Native async IM inbox respects ClientSettings.im_host
            seen_im_urls: list[str] = []
            im_wire = (
                field_varint(1, CMD_GET_MESSAGES_BY_USER_COMBO)
                + field_varint(2, 10001)
                + field_varint(3, 0)
                + field_bytes(6, b"")
                + field_str(7, "im-log")
            )

            async def fake_raw(method, url, **kw):
                seen_im_urls.append(url)
                if "/v1/message/" in url:
                    return _FakeResp(status_code=200, content=im_wire)
                return _FakeResp(status_code=200, text="<html>ok</html>")

            ac.http.raw_request = fake_raw  # type: ignore[method-assign]
            inbox = await ac.direct_inbox()
            assert inbox.log_id == "im-log"
            assert seen_im_urls[0].startswith("https://im-api-va.tiktok.com/v1/message/")

            # Native async login_by_sessionid persists into MemorySessionStore
            info = await ac.login_by_sessionid("SID_NATIVE_ASYNC")
            assert info["message"] == "success"
            assert await ac.is_session_valid() is True
            saved = store.load()
            assert saved is not None
            assert saved.cookies["sessionid"] == "SID_NATIVE_ASYNC"
            assert saved.im_host == "im-api-va.tiktok.com"

            # Settings roundtrip preserves im_host
            assert ClientSettings.model_validate(ac.get_settings()).im_host == "im-api-va.tiktok.com"

    asyncio.run(_run())


def test_domain_service_modules_and_client_mixin_delegation():
    """Verify domain-split service exports and that Client mixins delegate to `client.services`."""
    from unittest.mock import patch

    from tiktokrapi import DeviceProfile
    from tiktokrapi.services import (
        AsyncCommentService,
        AsyncDirectService,
        AsyncFeedService,
        AsyncHashtagService,
        AsyncInteractService,
        AsyncLiveService,
        AsyncMusicService,
        AsyncSearchService,
        CommentService,
        DirectService,
        FeedService,
        HashtagService,
        InteractService,
        LiveService,
        MusicService,
        SearchService,
        async_,
        comments,
        direct,
        feeds,
        hashtags,
        interact,
        live,
        music,
        search,
        sync,
        users,
    )

    assert users.UserService is UserService is sync.UserService
    assert users.AsyncUserService is AsyncUserService is async_.AsyncUserService
    assert feeds.FeedService is FeedService is sync.FeedService
    assert feeds.AsyncFeedService is AsyncFeedService is async_.AsyncFeedService
    assert comments.CommentService is CommentService is sync.CommentService
    assert comments.AsyncCommentService is AsyncCommentService is async_.AsyncCommentService
    assert interact.InteractService is InteractService is sync.InteractService
    assert interact.AsyncInteractService is AsyncInteractService is async_.AsyncInteractService
    assert search.SearchService is SearchService is sync.SearchService
    assert search.AsyncSearchService is AsyncSearchService is async_.AsyncSearchService
    assert hashtags.HashtagService is HashtagService is sync.HashtagService
    assert hashtags.AsyncHashtagService is AsyncHashtagService is async_.AsyncHashtagService
    assert music.MusicService is MusicService is sync.MusicService
    assert music.AsyncMusicService is AsyncMusicService is async_.AsyncMusicService
    assert direct.DirectService is DirectService is sync.DirectService
    assert direct.AsyncDirectService is AsyncDirectService is async_.AsyncDirectService
    assert live.LiveService is LiveService is sync.LiveService
    assert live.AsyncLiveService is AsyncLiveService is async_.AsyncLiveService

    c = Client(signer=_FakeSigner(), warmup=False)
    try:
        assert c._sec_uid_cache is c.services.users.sec_uid_cache
        assert c._uid_cache is c.services.users.uid_cache

        with (
            patch.object(c.services.users, "account_info", return_value={"message": "ok"}) as m_acc,
            patch.object(c.services.feeds, "fyp", return_value=[]) as m_fyp,
            patch.object(c.services.comments, "delete", return_value={"status_code": 0}) as m_cdel,
            patch.object(c.services.interact, "like", return_value={"status_code": 0}) as m_like,
            patch.object(c.services.interact, "delete_video", return_value={"status_code": 0}) as m_vdel,
            patch.object(c.services.interact, "visibility", return_value={"status_code": 0}) as m_vis,
            patch.object(c.services.search, "suggest", return_value=[]) as m_sug,
            patch.object(c.services.hashtags, "detail", return_value={"ok": 1}) as m_ht,
            patch.object(c.services.music, "detail", return_value={"ok": 2}) as m_mu,
            patch.object(c.services.direct, "relations", return_value={"ok": 3}) as m_dm,
            patch.object(c.services.live, "check_alive", return_value={"1": True}) as m_live,
        ):
            assert c.account_info() == {"message": "ok"}
            assert c.fyp(count=4) == []
            assert c.comment_delete(cid="9", aweme_id="10") == {"status_code": 0}
            assert c.like("10", check=True) == {"status_code": 0}
            assert c.delete_video("10", check=True) == {"status_code": 0}
            assert c.visibility("10", visibility=2, check=True) == {"status_code": 0}
            assert c.search_suggest("cats") == []
            assert c.hashtag_detail("fyp") == {"ok": 1}
            assert c.music_detail("77") == {"ok": 2}
            assert c.direct_relations(count=5) == {"ok": 3}
            assert c.live_check_alive("1") == {"1": True}

            m_acc.assert_called_once_with()
            m_fyp.assert_called_once_with(count=4)
            m_cdel.assert_called_once_with(cid="9", aweme_id="10", check=False)
            m_like.assert_called_once_with("10", check=True)
            m_vdel.assert_called_once_with("10", check=True)
            m_vis.assert_called_once_with("10", visibility=2, check=True)
            m_sug.assert_called_once_with("cats")
            m_ht.assert_called_once_with("fyp")
            m_mu.assert_called_once_with("77", language="en")
            m_dm.assert_called_once_with(
                count=5, min_time=0, max_time=0, source="share", with_fstatus=1
            )
            m_live.assert_called_once_with("1")

        # Live runtime updates on Client propagate to services
        c.set_device(DeviceProfile(ua="CustomUA/2.0", app_language="fr-FR"))
        c.im_host = "im-api-eu.tiktok.com"
        c.device_id = "9999999999999999999"
        assert c.services.direct._im_host(None) == "im-api-eu.tiktok.com"
        assert c.services.direct._device_id() == "9999999999999999999"
        assert c.services.live._device_id() == "9999999999999999999"
    finally:
        c.close()
