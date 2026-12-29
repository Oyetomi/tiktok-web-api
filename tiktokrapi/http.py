"""HTTP layer — curl_cffi session + signed-request orchestration with auto-refresh."""
from __future__ import annotations

import contextlib
import random
import threading
import time
from collections.abc import Callable
from typing import Any

from curl_cffi import requests as curl_requests

from . import config, exceptions
from .settings import DeviceProfile
from .signer import Signer
from .utils import merge_url


class HttpClient:
    """Cookie-bearing curl_cffi session with chrome impersonation, auto-signing,
    Set-Cookie msToken propagation, jittered pacing, and singleflight refresh-on-rejection."""

    def __init__(
        self,
        cookies: dict[str, str],
        signer: Signer,
        proxy: str | None = None,
        impersonate: str | None = None,
        ua: str | None = None,
        on_cookie_change: Callable[[dict[str, str]], None] | None = None,
        device: DeviceProfile | None = None,
        delay_range: tuple[float, float] | None = None,
        on_refresh: Callable[[], None] | None = None,
    ):
        self.cookies = dict(cookies)
        self.signer = signer
        self.device = device.model_copy() if device is not None else DeviceProfile()
        if ua is not None:
            self.device.ua = ua
        if impersonate is not None:
            self.device.impersonate = impersonate
        self.ua = self.device.ua
        self.delay_range = delay_range
        self.proxy = proxy

        self.session = curl_requests.Session(impersonate=self.device.impersonate)
        self._sync_session_cookies(self.cookies)
        if proxy:
            self.set_proxy(proxy)

        # singleflight refresh lock — only one thread refreshes at a time
        self._refresh_lock = threading.RLock()
        self._on_cookie_change = on_cookie_change
        self._on_refresh = on_refresh
        self._last_request_ts: float | None = None

    def _sync_session_cookies(self, cookies: dict[str, str]) -> None:
        """Replace curl_cffi jar cleanly on `.tiktok.com` to avoid duplicate empty-domain cookies."""
        with contextlib.suppress(Exception):
            self.session.cookies.clear()
        for k, v in cookies.items():
            if v:
                with contextlib.suppress(Exception):
                    self.session.cookies.set(k, v, domain=".tiktok.com", path="/")

    def _clear_ms_token(self) -> None:
        self.cookies.pop("msToken", None)
        self._sync_session_cookies(self.cookies)

    def set_proxy(self, proxy: str | None) -> None:
        self.proxy = proxy
        if proxy:
            self.session.proxies = {"http": proxy, "https": proxy}
        else:
            self.session.proxies = {}

    @property
    def ms_token(self) -> str:
        return self.cookies.get("msToken", "")

    @property
    def is_logged_in(self) -> bool:
        return bool(self.cookies.get("sessionid") or self.cookies.get("sid_tt"))

    def _ingest_set_cookie(self, response) -> bool:
        """Pull fresh cookies (especially msToken) from Set-Cookie and X-Ms-Token headers.
        Returns True if msToken changed."""
        changed = False
        for cookie in response.cookies.jar:
            if cookie.value and cookie.value != self.cookies.get(cookie.name):
                self.cookies[cookie.name] = cookie.value
                if cookie.name == "msToken":
                    changed = True
        headers = getattr(response, "headers", None) or {}
        for hk, hv in headers.items():
            if hk.lower() == "x-ms-token" and hv and hv != self.cookies.get("msToken"):
                self.cookies["msToken"] = hv
                self._sync_session_cookies(self.cookies)
                changed = True
        if changed and self._on_cookie_change:
            with contextlib.suppress(Exception):
                self._on_cookie_change(self.cookies)
        return changed

    def _is_token_reject(self, response) -> bool:
        """Heuristic: 200 OK + empty body = signature/token rejection."""
        if response.status_code != 200:
            return False
        body = response.content or b""
        return len(body) == 0

    def _maybe_delay(self) -> None:
        if not self.delay_range:
            return
        low, high = self.delay_range
        if self._last_request_ts is not None and high > 0:
            time.sleep(random.uniform(max(0.0, low), max(low, high)))
        self._last_request_ts = time.monotonic()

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
            "browser_version": d.browser_version,
            "channel": config.CHANNEL,
            "cookie_enabled": "true",
            "data_collection_enabled": "true",
            "device_platform": d.device_platform,
            "focus_state": "true",
            "history_len": "5",
            "is_fullscreen": "false",
            "is_page_visible": "true",
            "os": d.os,
            "priority_region": d.priority_region,
            "region": d.region,
            "screen_height": str(d.screen_height),
            "screen_width": str(d.screen_width),
            "tz_name": d.tz_name,
            "user_is_login": "true" if self.is_logged_in else "false",
            "webcast_language": d.webcast_language,
        }
        p.update({k: str(v) for k, v in overrides.items()})
        return p

    def _build_url(
        self,
        path: str,
        params: dict[str, Any],
        from_page: str,
        device_id: str | None,
        verify_fp: str | None,
        odin_id: str | None,
    ) -> str:
        base = self._base_params(from_page=from_page)
        if device_id:
            base["device_id"] = device_id
        if verify_fp:
            base["verifyFp"] = verify_fp
        if odin_id:
            base["odinId"] = odin_id
        base.update(params)
        if self.ms_token:
            base["msToken"] = self.ms_token
        return merge_url(f"{config.API_BASE}{path}", base)

    def _send_once(self, method: str, signed_url: str, headers: dict, body: str | None):
        """One transport-level send. Returns raw response."""
        return self.session.request(
            method, signed_url, headers=headers, data=body, timeout=config.DEFAULT_TIMEOUT
        )

    def request(
        self,
        path: str,
        *,
        method: str = "GET",
        params: dict[str, Any] | None = None,
        from_page: str = "fyp",
        device_id: str | None = None,
        verify_fp: str | None = None,
        odin_id: str | None = None,
        referer: str | None = None,
        sign: bool = True,
        body: str | None = None,
        _retried: bool = False,
    ) -> dict[str, Any]:
        """Build, sign, send, parse one TikTok API request.

        Pipeline:
          1. Optional jittered pacing delay.
          2. Build URL with current msToken from jar.
          3. Sign URL.
          4. Send. Always ingest Set-Cookie from response (even on success — token rotates).
          5. If response is token-reject (200/empty), singleflight refresh ONCE and retry.
          6. Parse JSON or raise typed error.
        """
        if not path.startswith("/"):
            path = "/" + path
        params = dict(params or {})

        if not _retried:
            self._maybe_delay()

        ms_before = self.ms_token
        url = self._build_url(path, params, from_page, device_id, verify_fp, odin_id)
        if sign:
            url = self.signer.sign(url, body=body or "")

        headers = {
            "User-Agent": self.ua,
            "Referer": referer or config.ROOT_REFERER,
            "Accept": "*/*",
            "Accept-Language": f"{self.device.browser_language},en;q=0.9",
        }
        if method == "POST" and self.cookies.get("tt_csrf_token"):
            headers["tt-csrf-token"] = self.cookies["tt_csrf_token"]

        r = self._send_once(method, url, headers, body)

        # Always propagate Set-Cookie even on success — fresh msToken rides accepted responses
        self._ingest_set_cookie(r)

        if r.status_code in (401, 403):
            raise exceptions.AuthError(f"{r.status_code}: {r.text[:200]}")
        if r.status_code == 429:
            raise exceptions.RateLimited("429 from server")

        if self._is_token_reject(r):
            if _retried:
                raise exceptions.SignatureError(
                    "200 with empty body — signature rejected after refresh retry. "
                    "msToken expired or session invalid."
                )
            with self._refresh_lock:
                if self.ms_token == ms_before and self._on_refresh is not None:
                    self._on_refresh()
                # If warmup did not rotate msToken, drop the rejected token before retrying
                if self.ms_token and self.ms_token == ms_before:
                    self._clear_ms_token()
            return self.request(
                path,
                method=method,
                params=params,
                from_page=from_page,
                device_id=device_id,
                verify_fp=verify_fp,
                odin_id=odin_id,
                referer=referer,
                sign=sign,
                body=body,
                _retried=True,
            )

        if not r.text.startswith(("{", "[")):
            raise exceptions.InvalidResponse(
                f"non-JSON body (status {r.status_code}): {r.text[:200]}"
            )

        try:
            return r.json()
        except Exception as e:
            raise exceptions.InvalidResponse(f"JSON parse failed: {e}") from e

    def close(self) -> None:
        self.session.close()
