"""HttpClient cookie refresh + token-reject retry semantics. Mocked transport."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tiktokrapi import exceptions
from tiktokrapi.http import HttpClient


class FakeJarCookie:
    def __init__(self, name, value):
        self.name = name
        self.value = value


class FakeResponse:
    def __init__(self, status_code=200, text='{"ok":1}', set_cookies=None):
        self.status_code = status_code
        self.text = text
        self.content = text.encode() if isinstance(text, str) else text
        jar = SimpleNamespace(jar=[FakeJarCookie(n, v) for n, v in (set_cookies or {}).items()])
        self.cookies = jar
        self.headers = {}

    def json(self):
        return json.loads(self.text)


def make_client(send_responses, signer=None):
    sig = signer or MagicMock()
    sig.sign = lambda u, **kw: u + "&X-Bogus=B&X-Gnarly=G"
    cookies = {"sessionid": "S", "msToken": "OLD_TOKEN", "tt_csrf_token": "C"}
    cb_calls = []
    c = HttpClient(cookies, sig, on_cookie_change=lambda updated: cb_calls.append(dict(updated)))
    # Patch transport
    iter_responses = iter(send_responses)
    c._send_once = lambda *a, **kw: next(iter_responses)
    c._cb_calls = cb_calls
    return c


def test_success_propagates_set_cookie_mstoken():
    c = make_client([FakeResponse(set_cookies={"msToken": "NEW_TOKEN"})])
    out = c.request("/api/post/item_list/", params={"secUid": "X"})
    assert out == {"ok": 1}
    assert c.cookies["msToken"] == "NEW_TOKEN"
    assert len(c._cb_calls) == 1
    assert c._cb_calls[0]["msToken"] == "NEW_TOKEN"


def test_no_callback_when_mstoken_unchanged():
    c = make_client([FakeResponse(set_cookies={"msToken": "OLD_TOKEN"})])
    c.request("/api/post/item_list/", params={"secUid": "X"})
    assert c._cb_calls == []  # value unchanged → no callback


def test_token_reject_triggers_one_retry():
    """200/empty → refresh → retry once. If second succeeds, return."""
    c = make_client([
        FakeResponse(text="", set_cookies={"msToken": "REFRESHED"}),
        FakeResponse(text='{"items":[]}', set_cookies={}),
    ])
    out = c.request("/api/post/item_list/", params={"secUid": "X"})
    assert out == {"items": []}
    assert c.cookies["msToken"] == "REFRESHED"


def test_two_consecutive_rejects_raises():
    c = make_client([
        FakeResponse(text=""),
        FakeResponse(text=""),
    ])
    with pytest.raises(exceptions.SignatureError):
        c.request("/api/post/item_list/", params={"secUid": "X"})


def test_401_raises_auth_error():
    c = make_client([FakeResponse(status_code=401, text="unauthorized")])
    with pytest.raises(exceptions.AuthError):
        c.request("/api/post/item_list/", params={"secUid": "X"})


def test_429_raises_rate_limited():
    c = make_client([FakeResponse(status_code=429, text="too many")])
    with pytest.raises(exceptions.RateLimited):
        c.request("/api/post/item_list/", params={"secUid": "X"})


def test_non_json_raises_invalid_response():
    c = make_client([FakeResponse(text="<html>WAF</html>")])
    with pytest.raises(exceptions.InvalidResponse):
        c.request("/api/post/item_list/", params={"secUid": "X"})


def test_token_reject_invokes_on_refresh_when_mstoken_unchanged():
    refreshed = []

    def do_refresh():
        refreshed.append(True)
        c.cookies["msToken"] = "WARMUP_TOKEN"

    c = make_client([
        FakeResponse(text=""),
        FakeResponse(text='{"ok":1}'),
    ])
    c._on_refresh = do_refresh
    out = c.request("/api/post/item_list/", params={"secUid": "X"})
    assert out == {"ok": 1}
    assert refreshed == [True]
    assert c.cookies["msToken"] == "WARMUP_TOKEN"


def test_set_proxy_updates_session():
    c = make_client([])
    c.set_proxy("http://user:pass@127.0.0.1:8080")
    assert c.proxy == "http://user:pass@127.0.0.1:8080"
    assert c.session.proxies == {
        "http": "http://user:pass@127.0.0.1:8080",
        "https": "http://user:pass@127.0.0.1:8080",
    }
    c.set_proxy(None)
    assert c.session.proxies == {}


def test_x_ms_token_header_rotates_mstoken():
    resp = FakeResponse(text='{"ok":1}')
    resp.headers = {"X-Ms-Token": "HEADER_MS_TOKEN_123"}
    c = make_client([resp])
    c.request("/api/post/item_list/", params={"secUid": "X"})
    assert c.cookies["msToken"] == "HEADER_MS_TOKEN_123"
    assert len(c._cb_calls) == 1


def test_stale_mstoken_cleared_when_refresh_does_not_rotate():
    c = make_client([
        FakeResponse(text=""),
        FakeResponse(text='{"items":[1]}'),
    ])
    c._on_refresh = lambda: None  # warmup returns without setting a new msToken
    out = c.request("/api/post/item_list/", params={"secUid": "X"})
    assert out == {"items": [1]}
    assert c.ms_token == ""
