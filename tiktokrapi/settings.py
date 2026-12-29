"""Per-client device profile and instagrapi-style session settings."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from . import config
from .utils import random_device_id


class DeviceProfile(BaseModel):
    """Per-client browser/device fingerprint parameters sent on every API call."""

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
    region: str = Field(default_factory=lambda: config.REGION)
    priority_region: str = Field(default_factory=lambda: config.PRIORITY_REGION)
    tz_name: str = Field(default_factory=lambda: config.TZ_NAME)
    screen_width: int = Field(default_factory=lambda: config.SCREEN_WIDTH)
    screen_height: int = Field(default_factory=lambda: config.SCREEN_HEIGHT)
    impersonate: str = Field(default_factory=lambda: config.IMPERSONATE)

    @classmethod
    def desktop_mac(cls) -> DeviceProfile:
        return cls(
            ua=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
            ),
            os="mac",
            device_platform="web_pc",
            browser_platform="MacIntel",
            browser_version=(
                "5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
            ),
            screen_width=1680,
            screen_height=1050,
            impersonate="chrome131",
        )

    @classmethod
    def desktop_windows(cls) -> DeviceProfile:
        return cls(
            ua=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            os="windows",
            device_platform="web_pc",
            browser_platform="Win32",
            browser_version=(
                "5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            screen_width=1920,
            screen_height=1080,
            impersonate="chrome131",
        )

    @classmethod
    def desktop_linux(cls) -> DeviceProfile:
        return cls(
            ua=(
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            os="linux",
            device_platform="web_pc",
            browser_platform="Linux x86_64",
            browser_version=(
                "5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            screen_width=1920,
            screen_height=1080,
            impersonate="chrome131",
        )

    @classmethod
    def mobile_android(cls) -> DeviceProfile:
        return cls(
            ua=(
                "Mozilla/5.0 (Linux; Android 6.0; Nexus 5 Build/MRA58N) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/145.0.0.0 Mobile Safari/537.36"
            ),
            os="android",
            device_platform="web_mobile",
            browser_platform="Linux armv8l",
            browser_version=(
                "5.0 (Linux; Android 6.0; Nexus 5 Build/MRA58N) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Mobile Safari/537.36"
            ),
            screen_width=1461,
            screen_height=1318,
            impersonate="chrome131",
        )

    @classmethod
    def mobile_ios(cls) -> DeviceProfile:
        return cls(
            ua=(
                "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"
            ),
            os="ios",
            device_platform="web_mobile",
            browser_platform="iPhone",
            browser_version=(
                "5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"
            ),
            screen_width=393,
            screen_height=852,
            impersonate="safari17_2_ios",
        )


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


class ClientSettings(BaseModel):
    """Serializable per-account client state (instagrapi-style settings.json)."""

    model_config = ConfigDict(extra="ignore")

    version: int = 1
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
