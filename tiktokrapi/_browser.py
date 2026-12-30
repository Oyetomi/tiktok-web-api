"""What the client tells TikTok about its browser, kept consistent across every request.

The user agent decides the rest: the TLS fingerprint, the client hints, and the version in the query
all follow from it. Region, device ID, and time zone are the real ones unless you set your own.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from functools import lru_cache
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import urlsplit

from curl_cffi.requests import BrowserType

from . import config

if TYPE_CHECKING:
    from .settings import DeviceProfile

Headers = dict[str, str | None]

# curl_cffi names, such as chrome152_macos, safari184_ios, and firefox160
_TARGETS = {
    "chrome": re.compile(r"chrome(\d+)a?(?:_macos)?"),
    "android": re.compile(r"chrome(\d+)_android"),
    "ios": re.compile(r"safari(\d\d)\d_ios"),
    "safari": re.compile(r"safari(\d\d)\d"),
    "firefox": re.compile(r"firefox(\d+)"),
}
_PAGE_DATA = re.compile(
    r'<script[^>]*id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', re.DOTALL
)


class PageDetails(NamedTuple):
    """What a TikTok page tells its own scripts about this visitor."""

    device_id: str = ""
    device_id_created: str = ""
    region: str = ""


def page_details(html: str) -> PageDetails:
    found = _PAGE_DATA.search(html)
    try:
        app = json.loads(found[1])["__DEFAULT_SCOPE__"]["webapp.app-context"] if found else {}
        device_id, region = str(app.get("wid") or ""), str(app.get("region") or "")
        return PageDetails(
            device_id if device_id.isdigit() else "", str(app.get("webIdCreatedTime") or ""), region.upper()
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return PageDetails()


def local_timezone() -> str:
    """This computer's time zone, such as Europe/Paris. "" when unknown, which includes Windows."""
    named = os.environ.get("TZ", "").lstrip(":")
    if "/" in named and not named.startswith("/"):
        return named
    try:
        return os.readlink("/etc/localtime").split("zoneinfo/")[1]
    except (OSError, IndexError):
        pass
    try:
        with open("/etc/timezone") as f:
            return f.read().strip()
    except OSError:
        return ""


def _family(ua: str) -> tuple[str, int]:
    for family, pattern in (
        ("ios", r"(?:iPhone|iPad).*Version/(\d+)"),
        ("android", r"Android.*Chrome/(\d+)"),
        ("chrome", r"Chrome/(\d+)"),
        ("firefox", r"Firefox/(\d+)"),
        ("safari", r"Version/(\d+).*Safari"),
    ):
        if found := re.search(pattern, ua):
            return family, int(found[1])
    return "chrome", 0


@lru_cache
def _versions(family: str) -> dict[int, str]:
    """The browser versions curl_cffi can imitate. A name for macOS wins over one without a system."""
    names = sorted(b.value for b in BrowserType)
    return {int(m[1]): name for name in names if (m := _TARGETS[family].fullmatch(name))}


def newest_version(family: str) -> int:
    return max(_versions(family))


def tls_target(ua: str) -> str:
    """The curl_cffi target closest to this user agent, preferring an older one over a newer one."""
    family, version = _family(ua)
    known = _versions(family)
    older = [v for v in known if v <= version]
    return known[max(older) if older else (min(known) if version else max(known))]


def client_hints(ua: str, system: str) -> Headers:
    """The `sec-ch-ua` headers of a Chromium browser. Other browsers don't send any."""
    family, version = _family(ua)
    if family not in ("chrome", "android"):
        return {}
    # Chromium derives the order and the filler brand from its version number.
    places = ((0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0))[version % 6]
    marks = " (:-./);=?_"
    filler = f"Not{marks[version % 11]}A{marks[(version + 1) % 11]}Brand"
    brands = ["", "", ""]
    for place, brand, number in zip(
        places,
        (filler, "Chromium", "Microsoft Edge" if "Edg/" in ua else "Google Chrome"),
        (("8", "99", "24")[version % 3], version, version),
        strict=True,
    ):
        brands[place] = f'"{brand}";v="{number}"'
    names = {"mac": "macOS", "windows": "Windows", "linux": "Linux", "android": "Android"}
    return {
        "sec-ch-ua": ", ".join(brands),
        "sec-ch-ua-mobile": "?1" if "Mobile" in ua else "?0",
        "sec-ch-ua-platform": f'"{names.get(system, "macOS")}"',
    }


def app_language(language: str) -> str:
    """The website's own name for a browser language: fr for fr-FR, but pt-BR and zh-Hant as they are."""
    return language if language.lower().startswith(("pt-", "zh-")) else language.split("-")[0]


def accept_language(language: str) -> str:
    base = language.split("-")[0]
    wanted = list(dict.fromkeys([language, base, "en-US", "en"] if base != "en" else [language, "en"]))
    return ",".join(f"{lang};q={1 - n / 10:.1f}" if n else lang for n, lang in enumerate(wanted))


def _media_kind(url: str) -> str:
    return "video" if "/video/" in url else "audio" if "music" in url or "audio" in url else "image"


class BrowserIdentity:
    """Shared by the sync and async transports."""

    device: DeviceProfile
    ua: str
    cookies: dict[str, str]
    proxy: str | None
    proxy_pool: Any
    session: Any
    page = PageDetails()

    if TYPE_CHECKING:

        @property
        def is_logged_in(self) -> bool: ...

    def use_device(self, device: DeviceProfile) -> None:
        self.device = device.model_copy()
        self.ua = self.device.ua
        self.session.impersonate = self.device.impersonate or tls_target(self.ua)

    @property
    def _account_region(self) -> str:
        return self.cookies.get("store-country-code", "").upper() if self.is_logged_in else ""

    @property
    def region(self) -> str:
        """Where TikTok sees this client, or the region you set."""
        return self.device.region or self.page.region or self._account_region or config.REGION

    @property
    def priority_region(self) -> str:
        """The account's region. Empty without a login, like on the website."""
        return self.device.priority_region or self._account_region

    @property
    def time_zone(self) -> str:
        """The zone you set, or this computer's. A proxy hides where you are, so it isn't sent then."""
        if self.device.tz_name:
            return self.device.tz_name
        return (local_timezone() if not self.proxy else "") or config.TZ_NAME

    def _base_params(self, **overrides: Any) -> dict[str, str]:
        """Standard query params present on every signed call."""
        d = self.device
        p = {
            "aid": config.AID,
            "app_language": d.app_language,
            "app_name": config.APP_NAME,
            "browser_language": d.browser_language,
            "browser_name": d.browser_name,
            "browser_online": "true",
            "browser_platform": d.browser_platform,
            "browser_version": d.browser_version or self.ua.removeprefix("Mozilla/"),
            "channel": config.CHANNEL,
            "cookie_enabled": "true",
            "data_collection_enabled": "true",
            "device_platform": d.device_platform,
            "focus_state": "true",
            "history_len": "5",
            "is_fullscreen": "false",
            "is_page_visible": "true",
            "os": d.os,
            "priority_region": self.priority_region,
            "region": self.region,
            "screen_height": str(d.screen_height),
            "screen_width": str(d.screen_width),
            "tz_name": self.time_zone,
            "user_is_login": "true" if self.is_logged_in else "false",
            "webcast_language": d.webcast_language,
        }
        if self.page.device_id_created:
            p["WebIdLastTime"] = self.page.device_id_created
        p.update({k: str(v) for k, v in overrides.items()})
        return p

    def browser_headers(self, method: str, url: str, given: Mapping[str, str | None] | None = None) -> Headers:
        """`given`, completed with what this browser sends for a page load or a script's request.

        A value of None removes a header that curl_cffi would add. It assumes that every request
        loads a page, which is wrong for nearly everything we send.
        """
        given = given or {}
        accept = next((v for k, v in given.items() if k.lower() == "accept"), None) or "*/*"
        ours: Headers = {
            "User-Agent": self.ua,
            **client_hints(self.ua, self.device.os),
            "Accept-Language": accept_language(self.device.browser_language),
        }
        if "text/html" not in accept:
            host = urlsplit(url).hostname or ""
            site = (
                "same-origin" if host == "www.tiktok.com"
                else "same-site" if host.endswith(".tiktok.com") else "cross-site"
            )
            media = method.upper() == "GET" and site == "cross-site"
            ours |= {
                "Accept": accept,
                "Sec-Fetch-Site": site,
                "Sec-Fetch-Mode": "no-cors" if media else "cors",
                "Sec-Fetch-Dest": _media_kind(url) if media else "empty",
                "Sec-Fetch-User": None,
                "Upgrade-Insecure-Requests": None,
                "Cache-Control": None,
            }
            if _family(self.ua)[0] in ("chrome", "android"):
                ours["Priority"] = "u=1, i"
            if method.upper() != "GET" or site == "same-site":
                ours["Origin"] = config.API_BASE
        named = {k.lower() for k in given}
        return {**{k: v for k, v in ours.items() if k.lower() not in named}, **given}

    def socket_headers(self, given: Mapping[str, str | None] | None = None) -> Headers:
        """`given`, without what Chrome leaves out when it opens a WebSocket."""
        left_out = (
            "sec-ch-ua", "sec-ch-ua-mobile", "sec-ch-ua-platform", "Accept", "Sec-Fetch-Site",
            "Sec-Fetch-Mode", "Sec-Fetch-Dest", "Sec-Fetch-User", "Upgrade-Insecure-Requests", "Priority",
        )
        return {
            **dict.fromkeys(left_out),
            "Accept-Language": accept_language(self.device.browser_language),
            **(given or {}),
        }
