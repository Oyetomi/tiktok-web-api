"""What the client says about its browser must never contradict itself. Only talks to this computer."""
from __future__ import annotations

import asyncio
import http.server
import json
import re
import threading
from urllib.parse import parse_qs, urlsplit

import pytest
from curl_cffi import requests
from curl_cffi.requests import BrowserType

from tiktokrapi import AsyncClient, Client, DeviceProfile, ProxyPool, _browser
from tiktokrapi._browser import (
    accept_language,
    app_language,
    client_hints,
    newest_version,
    page_details,
    tls_target,
)
from tiktokrapi.exceptions import LoginRequired
from tiktokrapi.settings import ClientSettings

PROFILES = ["desktop_mac", "desktop_windows", "desktop_linux", "mobile_android", "mobile_ios"]
PLATFORM = {"mac": "macOS", "windows": "Windows", "linux": "Linux", "android": "Android"}
API = "https://www.tiktok.com/api/x/"
LOGIN = {"sessionid": "x", "store-country-code": "fr"}
EDGE = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/900.0.0.0 Safari/537.36 Edg/900.0.0.0"
APP = {"wid": "7300000000000000009", "region": "NO", "webIdCreatedTime": "17"}
PAGE = (
    '<html><script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
    + json.dumps({"__DEFAULT_SCOPE__": {"webapp.app-context": APP}}) + "</script></html>"
)


@pytest.fixture(scope="module")
def server():
    """Remembers the headers that really arrive, after curl_cffi has added its own."""
    seen: list[dict[str, str]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append({k.lower(): v for k, v in self.headers.items()})
            self.send_response(200)
            self.send_header("content-length", "0")
            self.end_headers()

        do_POST = do_GET

        def log_message(self, *_):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}/", seen
    httpd.shutdown()


def client(cookies=None, **options):
    return Client(cookies or {}, warmup=False, **options)


def sent_params(cl):
    return {k: v[0] for k, v in parse_qs(urlsplit(cl.http._build_url("/api/x/", {}, "fyp", "1", None, None)).query,
                                         keep_blank_values=True).items()}


@pytest.mark.parametrize("name", PROFILES)
def test_every_request_names_one_browser_on_one_system(name, server):
    url, seen = server
    cl = client(device=getattr(DeviceProfile, name)())
    cl.http.session.get(url, headers=cl.http.browser_headers("GET", API, {"Referer": "https://www.tiktok.com/"}))
    got, params = seen[-1], sent_params(cl)
    version = re.search(r"(?:Chrome|Version)/(\d+)", got["user-agent"])[1]
    assert params["browser_version"] == got["user-agent"].removeprefix("Mozilla/")
    assert version in cl.http.session.impersonate
    if name == "mobile_ios":
        assert "sec-ch-ua" not in got
    else:
        assert f'"Google Chrome";v="{version}"' in got["sec-ch-ua"]
        assert got["sec-ch-ua-platform"] == f'"{PLATFORM[params["os"]]}"'
        assert got["sec-ch-ua-mobile"] == ("?1" if name == "mobile_android" else "?0")


def test_scripts_requests_do_not_look_like_page_loads(server):
    url, seen = server
    cl = client()
    cl.http.session.post(url, data="a=1", headers=cl.http.browser_headers("POST", API, {}))
    got = seen[-1]
    assert (got["sec-fetch-site"], got["sec-fetch-mode"], got["sec-fetch-dest"]) == ("same-origin", "cors", "empty")
    assert got["origin"] == "https://www.tiktok.com" and got["accept"] == "*/*"
    assert not {"sec-fetch-user", "upgrade-insecure-requests"} & set(got)

    cl.http.session.get(url, headers=cl.http.browser_headers("GET", API, {"Accept": "text/html"}))
    assert seen[-1]["sec-fetch-mode"] == "navigate" and "upgrade-insecure-requests" in seen[-1]


def test_other_hosts_and_your_own_headers():
    http_ = client().http
    assert http_.browser_headers("GET", "https://webcast.tiktok.com/x")["Sec-Fetch-Site"] == "same-site"
    video = http_.browser_headers("GET", "https://v16.tiktokcdn.com/video/tos/x")
    assert (video["Sec-Fetch-Mode"], video["Sec-Fetch-Dest"]) == ("no-cors", "video") and "Origin" not in video
    assert http_.browser_headers("POST", "https://upload.example.com/x")["Sec-Fetch-Mode"] == "cors"
    yours = http_.browser_headers("POST", API, {"origin": "https://a.example", "user-agent": "me"})
    assert yours["origin"] == "https://a.example" and yours["user-agent"] == "me"
    assert "Origin" not in yours and "User-Agent" not in yours


def test_client_hints_match_the_real_ones(server):
    url, seen = server
    for name in [b.value for b in BrowserType if re.fullmatch(r"chrome1[1-9]\d\w*", b.value)]:
        requests.get(url, impersonate=name)
        assert client_hints(seen[-1]["user-agent"], "mac")["sec-ch-ua"] == seen[-1]["sec-ch-ua"], name


def test_tls_follows_the_user_agent():
    newest = newest_version("chrome")
    assert tls_target(DeviceProfile().ua).startswith(f"chrome{newest}")
    assert tls_target(EDGE).startswith(f"chrome{newest}")  # newer than curl_cffi knows
    assert tls_target("Mozilla/5.0 (X11; Linux x86_64) Chrome/140.0.0.0 Safari/537.36") == "chrome136"
    assert "Microsoft Edge" in client_hints(EDGE, "windows")["sec-ch-ua"]
    assert tls_target("Mozilla/5.0 (X11; Linux x86_64; rv:999.0) Gecko/20100101 Firefox/999.0").startswith("firefox")
    cl = client()
    cl.set_device(DeviceProfile.mobile_ios())
    assert cl.http.session.impersonate.endswith("_ios")


def test_a_custom_user_agent_brings_its_system_along():
    cl = client(ua=EDGE)
    assert (cl.device.os, cl.device.browser_platform, cl.http.ua) == ("windows", "Win32", EDGE)
    assert sent_params(cl)["browser_version"] == EDGE.removeprefix("Mozilla/")


def test_locale_reaches_every_request_in_both_clients():
    def check(cl):
        cl.set_locale("fr-CA", region="CA", tz_name="America/Toronto")
        got = sent_params(cl)
        assert (got["region"], got["priority_region"], got["tz_name"]) == ("CA", "CA", "America/Toronto")
        assert (got["browser_language"], got["app_language"]) == ("fr-CA", "fr")
        assert cl.http.browser_headers("GET", API)["Accept-Language"] == "fr-CA,fr;q=0.9,en-US;q=0.8,en;q=0.7"

    async def go():
        ac = AsyncClient({}, warmup=False)
        check(ac)
        await ac.close()

    check(client())
    asyncio.run(go())
    assert accept_language("en-GB") == "en-GB,en;q=0.9"
    assert [app_language(x) for x in ("de-DE", "pt-BR", "zh-Hant-TW")] == ["de", "pt-BR", "zh-Hant-TW"]


def test_region_and_time_zone_are_the_real_ones(monkeypatch):
    monkeypatch.setattr(_browser, "local_timezone", lambda: "Asia/Tokyo")
    out, logged_in = sent_params(client()), sent_params(client(LOGIN))
    assert (out["tz_name"], out["priority_region"]) == ("Asia/Tokyo", "")
    assert (logged_in["region"], logged_in["priority_region"]) == ("FR", "FR")
    # A proxy is there to hide where you are, so this computer's time zone stays here.
    assert sent_params(client(proxy="http://127.0.0.1:1"))["tz_name"] == "America/New_York"


def test_local_time_zone(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Oslo")
    assert _browser.local_timezone() == "Europe/Oslo"
    monkeypatch.delenv("TZ")
    monkeypatch.setattr(_browser.os, "readlink", lambda _p: "/var/db/timezone/zoneinfo/America/Argentina/Salta")
    assert _browser.local_timezone() == "America/Argentina/Salta"


def test_the_device_id_comes_from_tiktok_and_is_saved(tmp_path):
    path = tmp_path / "settings.json"
    ClientSettings(cookies=LOGIN).dump(path)
    cl = Client.from_settings(path, warmup=False)
    cl._learn_from_page(PAGE)
    got = parse_qs(urlsplit(cl.http._build_url("/api/x/", {}, "fyp", cl.device_id, None, None)).query)
    assert got["device_id"] == ["7300000000000000009"] and got["WebIdLastTime"] == ["17"] and got["region"] == ["NO"]
    assert ClientSettings.load(path).device_id == cl.http.device_id == "7300000000000000009"

    yours = client(device_id="42")
    yours._learn_from_page(PAGE)
    assert yours.device_id == "42" and sent_params(yours)["region"] == "NO"


@pytest.mark.parametrize("html", ["", "<html>please wait</html>", PAGE.replace("7300000000000000009", "x"),
                                  PAGE.replace('"webapp.app-context"', '"other"')])
def test_a_page_without_details_changes_nothing(html):
    cl = client()
    before = cl.device_id
    cl._learn_from_page(html)
    assert cl.device_id == before and not page_details(html).device_id


def old_settings(**device):
    chrome = "(Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
    return {"version": 1, "device_id": "5", "cookies": LOGIN, "device": {
        "ua": f"Mozilla/5.0 {chrome}", "browser_version": f"5.0 {chrome}", "os": "mac", "browser_platform": "MacIntel",
        "browser_language": "en-US", "app_language": "en-US", "webcast_language": "en-US", "region": "US",
        "priority_region": "US", "tz_name": "America/New_York", "screen_width": 1680, "screen_height": 1050,
        "impersonate": "chrome131", **device}}


def test_old_settings_files_get_a_browser_that_agrees_with_itself():
    saved = ClientSettings.model_validate(old_settings())
    assert saved.device == DeviceProfile.desktop_mac() and saved.version == 2 and saved.device_id == "5"


def test_old_settings_keep_what_you_chose():
    real = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/999.0.0.0 Safari/537.36"
    device = ClientSettings.model_validate(old_settings(ua=real, region="GB", tz_name="Europe/London")).device
    assert (device.ua, device.region, device.tz_name) == (real, "GB", "Europe/London")
    assert (device.os, device.browser_platform) == ("windows", "Win32")  # logging in from Windows used to say mac


def test_our_browser_updates_itself_but_yours_does_not():
    ours = DeviceProfile(ua=DeviceProfile().ua.replace(str(newest_version("chrome")), "120"))
    assert ClientSettings(device=ours).device.ua == DeviceProfile().ua
    assert ClientSettings(device=DeviceProfile(ua=ours.ua + " Mine/1")).device.ua.endswith("Chrome/120.0.0.0 Safari/537.36 Mine/1")


def test_a_login_stays_on_one_proxy_by_default():
    pool = ProxyPool(["http://a:1", "http://b:1"], strategy="round_robin")
    assert {pool.for_request(authenticated=True) for _ in range(4)} == {"http://a:1"}
    assert {pool.for_request() for _ in range(4)} == {"http://a:1", "http://b:1"}


def test_sockets_leave_out_page_headers():
    got = client().http.socket_headers({"Origin": "https://www.tiktok.com"})
    assert got["Sec-Fetch-Mode"] is None and got["sec-ch-ua"] is None and got["Origin"] == "https://www.tiktok.com"


def test_a_read_that_needs_a_login_is_not_an_empty_result():
    class Resp:
        status_code, headers, cookies = 200, {}, None
        text = '{"status_code": 2483, "status_msg": "Please login your account first"}'
        content = text.encode()

        def json(self):
            return json.loads(self.text)

    cl = client()
    cl.http._send_once = lambda *_: Resp()
    with pytest.raises(LoginRequired):
        list(cl.iter_search_videos("cats", amount=5))
    cl.http.request("/api/commit/item/digg/", method="POST")  # an action reports its own refusal

    async def go():
        async with AsyncClient({}, warmup=False) as ac:
            async def send(*_):
                return Resp()

            ac.http._send_once = send
            with pytest.raises(LoginRequired):
                await ac.search_videos("cats")

    asyncio.run(go())
