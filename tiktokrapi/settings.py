"""Per-client device profile and instagrapi-style session settings."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import config
from ._browser import newest_version
from .utils import random_device_id

_SYSTEMS = {
    "mac": "Macintosh; Intel Mac OS X 10_15_7",
    "windows": "Windows NT 10.0; Win64; x64",
    "linux": "X11; Linux x86_64",
    "android": "Linux; Android 10; K",
}


def _chrome(system: str, version: int | None = None) -> str:
    """The user agent of Chrome on `system`, in the newest version that curl_cffi can imitate."""
    mobile = system == "android"
    version = version or newest_version("android" if mobile else "chrome")
    return (
        f"Mozilla/5.0 ({_SYSTEMS[system]}) AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/{version}.0.0.0 {'Mobile ' if mobile else ''}Safari/537.36"
    )


class DeviceProfile(BaseModel):
    """The browser that a client presents itself as.

    An empty `region`, `priority_region`, `tz_name`, `browser_version`, or `impersonate` is filled in
    for each request: where TikTok sees you, this computer's time zone, and what matches the user agent.
    """

    model_config = ConfigDict(extra="ignore")

    ua: str = Field(default_factory=lambda: config.UA)
    os: str = Field(default_factory=lambda: config.OS)
    device_platform: str = Field(default_factory=lambda: config.DEVICE_PLATFORM)
    browser_name: str = Field(default_factory=lambda: config.BROWSER_NAME)
    browser_platform: str = Field(default_factory=lambda: config.BROWSER_PLATFORM)
    browser_version: str = Field(default_factory=lambda: config.BROWSER_VERSION)
    browser_language: str = Field(default_factory=lambda: config.BROWSER_LANGUAGE)
    app_language: str = Field(default_factory=lambda: config.APP_LANGUAGE)
    webcast_language: str = Field(default_factory=lambda: config.WEBCAST_LANGUAGE)
    region: str = ""
    priority_region: str = ""
    tz_name: str = ""
    screen_width: int = Field(default_factory=lambda: config.SCREEN_WIDTH)
    screen_height: int = Field(default_factory=lambda: config.SCREEN_HEIGHT)
    impersonate: str = Field(default_factory=lambda: config.IMPERSONATE)

    @classmethod
    def desktop_mac(cls) -> DeviceProfile:
        return cls()

    @classmethod
    def desktop_windows(cls) -> DeviceProfile:
        return cls(ua=_chrome("windows"), os="windows", browser_platform="Win32", screen_width=1920, screen_height=1080)

    @classmethod
    def desktop_linux(cls) -> DeviceProfile:
        return cls(ua=_chrome("linux"), os="linux", browser_platform="Linux x86_64", screen_width=1920, screen_height=1080)

    @classmethod
    def mobile_android(cls) -> DeviceProfile:
        return cls(
            ua=_chrome("android"),
            os="android",
            device_platform="web_mobile",
            browser_platform="Linux armv81",
            screen_width=412,
            screen_height=915,
        )

    @classmethod
    def mobile_ios(cls) -> DeviceProfile:
        return cls(
            ua=(
                "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
                "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
            ),
            os="ios",
            device_platform="web_mobile",
            browser_platform="iPhone",
            screen_width=393,
            screen_height=852,
        )

    @classmethod
    def from_ua(cls, ua: str) -> DeviceProfile:
        """The profile for a browser's own user agent, so that the system and platform match it."""
        profile = (
            cls.mobile_android() if "Android" in ua
            else cls.mobile_ios() if "iPhone" in ua
            else cls.desktop_windows() if "Windows" in ua
            else cls.desktop_linux() if "Linux" in ua
            else cls.desktop_mac()
        )
        return profile.model_copy(update={"ua": ua}) if ua else profile

    def with_ua(self, ua: str) -> DeviceProfile:
        """This profile with another user agent, and with the system and platform that belong to it."""
        if ua == self.ua:
            return self.model_copy()
        matching = DeviceProfile.from_ua(ua)
        if matching.os == self.os:
            return self.model_copy(update={"ua": ua, "browser_version": "", "impersonate": ""})
        yours = ("browser_language", "app_language", "webcast_language", "region", "priority_region", "tz_name")
        return matching.model_copy(update={k: getattr(self, k) for k in yours})

    def _refreshed(self, saved_by: int) -> DeviceProfile:
        """This profile, with an up-to-date browser if it is one of ours. Browsers update themselves too."""
        new = self
        if saved_by < 2:  # these had two Chrome versions at once, and always claimed to be in New York
            old = {"region": "US", "priority_region": "US", "tz_name": "America/New_York", "app_language": "en-US",
                   "webcast_language": "en-US"}
            matching = DeviceProfile.from_ua(self.ua)
            kept = {k: getattr(self, k) for k in ("browser_language", *old) if getattr(self, k) != old.get(k)}
            if "Nexus 5 Build/MRA58N" in self.ua:
                kept["ua"] = _chrome("android")
            if matching.os == self.os == "mac":
                kept |= {"screen_width": self.screen_width, "screen_height": self.screen_height}
            new = matching.model_copy(update=kept)
        for system in ("mac", "windows", "linux"):
            used = re.search(r"Chrome/(\d+)", new.ua)
            if used and new.ua == _chrome(system, int(used[1])) and int(used[1]) < newest_version("chrome"):
                new = new.model_copy(update={"ua": _chrome(system), "browser_version": "", "impersonate": ""})
        return new


def account_id(cookies: dict[str, str]) -> str:
    """The numeric ID of the logged-in account, which stays the same across logins. "" when unknown."""
    found = re.match(r"(\d{5,})(?:%3A|:)", cookies.get("multi_sids", ""), re.IGNORECASE)
    return found[1] if found else ""


class ActionHistory(BaseModel):
    """What an account did in the last day, and whether it is taking a break. Times are Unix seconds."""

    model_config = ConfigDict(extra="ignore")

    times: list[float] = Field(default_factory=list)
    paused_until: float = 0.0
    paused_because: str = ""
    pause_changed: float = 0.0


SETTINGS_VERSION = 2


class ClientSettings(BaseModel):
    """Serializable per-account client state (instagrapi-style settings.json)."""

    model_config = ConfigDict(extra="ignore")

    version: int = SETTINGS_VERSION
    cookies: dict[str, str] = Field(default_factory=dict)
    device: DeviceProfile = Field(default_factory=DeviceProfile)
    device_id: str = Field(default_factory=random_device_id)
    verify_fp: str = ""
    odin_id: str = ""
    proxy: str | None = None
    delay_range: tuple[float, float] | None = None
    im_host: str = "im-api-sg.tiktok.com"
    ticket_guard_private_key_pem: str | None = None
    ticket_guard_ticket: str = ""
    ticket_guard_ts_sign: str = ""
    actions: ActionHistory = Field(default_factory=ActionHistory)

    @model_validator(mode="after")
    def _bring_up_to_date(self) -> ClientSettings:
        self.device = self.device._refreshed(self.version)
        self.version = SETTINGS_VERSION
        return self

    def dump(self, path: str | Path) -> Path:
        """Atomically persist settings to JSON."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_path = tempfile.mkstemp(
            prefix=".settings_", suffix=".json", dir=target.parent
        )
        try:
            with os.fdopen(tmp_fd, "w") as f:
                json.dump(self.model_dump(mode="json"), f, indent=2)
            os.replace(tmp_path, target)
        except Exception:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise
        return target

    @classmethod
    def load(cls, path: str | Path) -> ClientSettings:
        """Load settings from unified settings.json, Cookie-Editor array, or flat cookie dict."""
        raw: Any = json.loads(Path(path).read_text())
        if isinstance(raw, list):
            cookies = {c["name"]: c["value"] for c in raw if isinstance(c, dict) and "name" in c}
            return cls(cookies=cookies, verify_fp=cookies.get("s_v_web_id", ""))
        if isinstance(raw, dict):
            if "device" in raw or "device_id" in raw or "version" in raw:
                data = dict(raw)
                raw_cookies = data.get("cookies")
                if isinstance(raw_cookies, list):
                    data["cookies"] = {
                        c["name"]: c["value"]
                        for c in raw_cookies
                        if isinstance(c, dict) and "name" in c
                    }
                settings = cls.model_validate(data)
                if not settings.verify_fp and settings.cookies.get("s_v_web_id"):
                    settings.verify_fp = settings.cookies["s_v_web_id"]
                return settings
            if "cookies" in raw and isinstance(raw["cookies"], (list, dict)):
                raw_cookies = raw["cookies"]
                cookies = (
                    {c["name"]: c["value"] for c in raw_cookies if isinstance(c, dict) and "name" in c}
                    if isinstance(raw_cookies, list)
                    else {str(k): str(v) for k, v in raw_cookies.items()}
                )
                return cls(cookies=cookies, verify_fp=cookies.get("s_v_web_id", ""))
            cookies = {str(k): str(v) for k, v in raw.items() if isinstance(v, str)}
            return cls(cookies=cookies, verify_fp=cookies.get("s_v_web_id", ""))
        raise ValueError(f"Unsupported session/settings JSON format in {path}")
