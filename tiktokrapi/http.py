"""HTTP layer — curl_cffi session + signed-request orchestration with auto-refresh,
retry/backoff (429, 5xx, network), proxy pool, streaming downloads, and plugin hooks."""
from __future__ import annotations

import contextlib
import os
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, cast

from curl_cffi import CurlError
from curl_cffi import requests as curl_requests

from . import config, exceptions
from ._retry import TRANSIENT_HTTP_STATUSES, is_repeatable, retry_error, retry_status
from .endpoints import RequestSpec
from .pacing import ActionPacer, next_slot
from .plugins import ProxyPool, RequestContext, SignerProtocol
from .settings import DeviceProfile
from .utils import merge_url

HttpMethod = Literal["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD", "TRACE", "PATCH", "QUERY"]
MAX_HANDLER_RETRIES = 2


class HttpClient:
    """Cookie-bearing curl_cffi session with chrome impersonation, auto-signing,
    Set-Cookie/X-Ms-Token propagation, jittered pacing, proxy rotation, retry/backoff,
    plugin hooks, centralized exception recovery, and singleflight refresh-on-rejection."""

    def __init__(
        self,
        cookies: dict[str, str],
        signer: SignerProtocol,
        proxy: str | None = None,
        impersonate: str | None = None,
        ua: str | None = None,
        on_cookie_change: Callable[[dict[str, str]], None] | None = None,
        device: DeviceProfile | None = None,
        delay_range: tuple[float, float] | None = None,
        on_refresh: Callable[[], None] | None = None,
        proxy_pool: ProxyPool | None = None,
        max_retries: int = 0,
        backoff_base: float = 1.0,
        handle_exception: Callable[[RequestContext, Exception], bool] | None = None,
        device_id: str | None = None,
        verify_fp: str | None = None,
        odin_id: str | None = None,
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
        self.proxy_pool = proxy_pool
        self.proxy = proxy_pool.current if proxy_pool else proxy
        self.max_retries = max(0, int(max_retries))
        self.backoff_base = max(0.0, float(backoff_base))
        self.handle_exception = handle_exception
        self.device_id = device_id
        self.verify_fp = verify_fp
        self.odin_id = odin_id
        self._plugins: list[Any] = []

        self.closed = False
        self.session: curl_requests.Session[Any] = curl_requests.Session(
            impersonate=self.device.impersonate
        )
        # Re-entrant locks serialize curl_cffi session access across threads (e.g. AsyncClient)
        self._session_lock = threading.RLock()
        self._refresh_lock = threading.RLock()
        self._sync_session_cookies(self.cookies)
        if self.proxy:
            self.set_proxy(self.proxy)

        self._on_cookie_change = on_cookie_change
        self._on_refresh = on_refresh
        self._last_request_ts: float | None = None
        self._pace_lock = threading.Lock()
        self.actions: ActionPacer | None = None

    def _sync_session_cookies(self, cookies: dict[str, str]) -> None:
        """Replace curl_cffi jar cleanly on `.tiktok.com` to avoid duplicate empty-domain cookies."""
        with self._session_lock:
            with contextlib.suppress(Exception):
                self.session.cookies.clear()
            for k, v in cookies.items():
                if v:
                    with contextlib.suppress(Exception):
                        self.session.cookies.set(k, v, domain=".tiktok.com", path="/")

    def _clear_ms_token(self) -> None:
        with self._session_lock:
            self.cookies.pop("msToken", None)
            self._sync_session_cookies(self.cookies)

    def set_proxy(self, proxy: str | None) -> None:
        with self._session_lock:
            self.proxy = proxy
            if proxy:
                self.session.proxies = {"http": proxy, "https": proxy}
            else:
                self.session.proxies = {}

    def set_proxy_pool(self, pool: ProxyPool | None) -> None:
        self.proxy_pool = pool
        if pool is not None:
            self.set_proxy(pool.current)
        else:
            self.set_proxy(None)

    def attach_plugin(self, plugin: Any) -> None:
        if plugin not in self._plugins:
            self._plugins.append(plugin)

    def detach_plugin(self, plugin: Any) -> None:
        if plugin in self._plugins:
            self._plugins.remove(plugin)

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
        with self._session_lock:
            jar = getattr(getattr(response, "cookies", None), "jar", None) or ()
            for cookie in jar:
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
            snapshot = dict(self.cookies) if changed else None
        if snapshot is not None and self._on_cookie_change:
            with contextlib.suppress(Exception):
                self._on_cookie_change(snapshot)
        return changed

    def _is_token_reject(self, response) -> bool:
        """Heuristic: 200 OK + empty body = signature/token rejection."""
        if response.status_code != 200:
            return False
        body = response.content or b""
        return len(body) == 0

    def _maybe_delay(self) -> None:
        with self._pace_lock:
            slot = self._last_request_ts = next_slot(self._last_request_ts, self.delay_range)
        delay = slot - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def _backoff_sleep(self, retry_index: int) -> None:
        if self.backoff_base > 0:
            time.sleep(self.backoff_base * (2 ** retry_index))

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
        with self._session_lock:
            return self.session.request(
                cast(HttpMethod, method.upper()),
                signed_url,
                headers=headers,
                data=body,
                timeout=config.DEFAULT_TIMEOUT,
            )

    def _emit_before(self, ctx: RequestContext) -> None:
        for plugin in list(self._plugins):
            fn = getattr(plugin, "before_request", None)
            if callable(fn):
                fn(ctx)

    def _emit_after(self, ctx: RequestContext, response: Any) -> None:
        for plugin in list(self._plugins):
            fn = getattr(plugin, "after_response", None)
            if callable(fn):
                fn(ctx, response)

    def _emit_error(self, ctx: RequestContext, exc: Exception) -> None:
        for plugin in list(self._plugins):
            fn = getattr(plugin, "on_error", None)
            if callable(fn):
                fn(ctx, exc)

    def _try_handle_exception(self, ctx: RequestContext, exc: Exception) -> bool:
        """Ask registered recovery handler / plugins whether the request should be retried."""
        if self.handle_exception is not None and self.handle_exception(ctx, exc):
            return True
        for plugin in list(self._plugins):
            fn = getattr(plugin, "handle_exception", None)
            if callable(fn) and fn(ctx, exc):
                return True
        return False

    def ws_connect(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Open a synchronous WebSocket using this client's Chrome TLS session, cookies, and proxy."""
        if self.proxy_pool is not None:
            self.set_proxy(self.proxy_pool.for_request(authenticated=self.is_logged_in))
        return self.session.ws_connect(
            url,
            headers=headers,
            timeout=timeout or config.DEFAULT_TIMEOUT,
        )

    def raw_request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
        allow_redirects: bool = True,
        ingest_cookies: bool = True,
        retry_transient: bool = True,
        repeatable: bool | None = None,
        stream: bool = False,
    ):
        """Unified transport helper for non-signed calls (IM protobuf, downloads, redirects, uploads).

        Applies thread safety, proxy pool selection, transient 5xx/CurlError retries, and cookie sync.
        A POST is only re-sent when it cannot have been processed; pass `repeatable=True` for one
        that is safe to send twice.
        """
        attempts = (self.max_retries + 1) if retry_transient else 1
        if repeatable is None:
            repeatable = is_repeatable(method)
        last_exc: Exception | None = None
        for attempt in range(attempts):
            if self.proxy_pool is not None and attempt == 0:
                self.set_proxy(self.proxy_pool.for_request(authenticated=self.is_logged_in))
            try:
                with self._session_lock:
                    resp = self.session.request(
                        cast(HttpMethod, method.upper()),
                        url,
                        headers=headers,
                        data=data,
                        timeout=timeout or config.DEFAULT_TIMEOUT,
                        allow_redirects=allow_redirects,
                        stream=stream,
                    )
                if ingest_cookies:
                    self._ingest_set_cookie(resp)
                if (
                    retry_transient
                    and retry_status(resp.status_code, repeatable=repeatable)
                    and attempt < attempts - 1
                ):
                    if stream:
                        with contextlib.suppress(Exception):
                            resp.close()
                    if self.proxy_pool is not None:
                        self.set_proxy(self.proxy_pool.next())
                    self._backoff_sleep(attempt)
                    continue
                return resp
            except (CurlError, OSError) as exc:
                last_exc = exc
                if attempt < attempts - 1 and retry_error(exc, repeatable=repeatable):
                    if self.proxy_pool is not None:
                        self.set_proxy(self.proxy_pool.next())
                    self._backoff_sleep(attempt)
                    continue
                raise exceptions.NetworkError(f"{method} {url[:80]} failed: {exc}") from exc
        raise exceptions.NetworkError(f"{method} {url[:80]} failed: {last_exc}")

    def stream_to_file(
        self,
        url: str,
        dest: str | Path,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        chunk_size: int = 65536,
        progress_callback: Callable[[int, int | None], None] | None = None,
        validator: Callable[[bytes], bool] | None = None,
    ) -> tuple[int, dict[str, str]]:
        """Stream a remote resource to `dest` atomically without buffering the whole file in RAM.

        Returns `(bytes_written, response_headers)`. Raises `InvalidResponse` if HTTP != 200,
        body is empty, or `validator(first_chunk)` returns False.
        """
        target = Path(dest)
        target.parent.mkdir(parents=True, exist_ok=True)

        resp = self.raw_request(
            "GET",
            url,
            headers=headers,
            timeout=timeout or config.DEFAULT_TIMEOUT * 3,
            ingest_cookies=False,
            stream=True,
        )
        try:
            resp_headers = dict(getattr(resp, "headers", None) or {})
            if resp.status_code != 200:
                raise exceptions.InvalidResponse(
                    f"download failed (status {resp.status_code}) from {url[:60]}"
                )
            total_hdr = next(
                (v for k, v in resp_headers.items() if k.lower() == "content-length"), None
            )
            total_bytes = int(total_hdr) if (total_hdr and total_hdr.isdigit()) else None

            tmp_fd, tmp_path = tempfile.mkstemp(
                prefix=".dl_", suffix=".part", dir=target.parent
            )
            written = 0
            first_bytes = bytearray()
            validated = validator is None
            try:
                with os.fdopen(tmp_fd, "wb") as f:
                    iterator = (
                        resp.iter_content(chunk_size=chunk_size)
                        if hasattr(resp, "iter_content")
                        else [resp.content]
                    )
                    for chunk in iterator:
                        if not chunk:
                            continue
                        if not validated and validator is not None:
                            first_bytes.extend(chunk)
                            if len(first_bytes) >= 64:
                                if not validator(bytes(first_bytes[:64])):
                                    raise exceptions.InvalidResponse(
                                        f"download failed content validation from {url[:60]}"
                                    )
                                validated = True
                        f.write(chunk)
                        written += len(chunk)
                        if progress_callback is not None:
                            progress_callback(written, total_bytes)
                if written == 0:
                    raise exceptions.InvalidResponse(f"empty response body from {url[:60]}")
                if not validated and validator is not None and not validator(bytes(first_bytes)):
                    raise exceptions.InvalidResponse(
                        f"download failed content validation from {url[:60]}"
                    )
                os.replace(tmp_path, target)
            except Exception:
                with contextlib.suppress(OSError):
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                raise
            return written, resp_headers
        finally:
            with contextlib.suppress(Exception):
                resp.close()

    def execute(self, spec: RequestSpec) -> dict[str, Any]:
        """Execute a Sans-I/O `RequestSpec` synchronously."""
        return self.request(
            spec.path,
            method=spec.method,
            params=spec.params,
            from_page=spec.from_page,
            referer=spec.referer,
            sign=spec.sign,
            body=spec.body,
            content_type=spec.content_type,
            cleanup=spec.cleanup,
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
        content_type: str | None = None,
        cleanup: bool = False,
        _retried: bool = False,
        _rate_retry: int = 0,
        _handler_retry: int = 0,
    ) -> dict[str, Any]:
        """Build, sign, send, parse one TikTok API request."""
        if not path.startswith("/"):
            path = "/" + path
        req_params = dict(params or {})
        acting = self.actions if method.upper() == "POST" else None

        if not _retried and _rate_retry == 0 and _handler_retry == 0:
            if acting is not None:
                acting.wait(cleanup=cleanup)
            self._maybe_delay()

        if self.proxy_pool is not None and not _retried and _rate_retry == 0 and _handler_retry == 0:
            self.set_proxy(self.proxy_pool.for_request(authenticated=self.is_logged_in))

        headers = {
            "User-Agent": self.ua,
            "Referer": referer or config.ROOT_REFERER,
            "Accept": "*/*",
            "Accept-Language": f"{self.device.browser_language},en;q=0.9",
        }
        if method == "POST" and self.cookies.get("tt_csrf_token"):
            headers["tt-csrf-token"] = self.cookies["tt_csrf_token"]
        if content_type:
            headers["Content-Type"] = content_type

        ctx = RequestContext(
            method=method,
            path=path,
            params=req_params,
            headers=headers,
            body=body,
            attempt=_rate_retry + (1 if _retried else 0) + _handler_retry,
        )
        self._emit_before(ctx)

        def _retry(
            *,
            retried: bool = _retried,
            rate_retry: int = _rate_retry,
            handler_retry: int = _handler_retry,
        ) -> dict[str, Any]:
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
                content_type=content_type,
                cleanup=cleanup,
                _retried=retried,
                _rate_retry=rate_retry,
                _handler_retry=handler_retry,
            )

        def _fail(err: Exception) -> dict[str, Any]:
            self._emit_error(ctx, err)
            if _handler_retry < MAX_HANDLER_RETRIES and self._try_handle_exception(ctx, err):
                return _retry(retried=False, rate_retry=0, handler_retry=_handler_retry + 1)
            if acting is not None:
                acting.saw_error(err)
            raise err

        repeatable = is_repeatable(ctx.method)
        ms_before = self.ms_token
        eff_device_id = device_id if device_id is not None else self.device_id
        eff_verify_fp = verify_fp if verify_fp is not None else self.verify_fp
        eff_odin_id = odin_id if odin_id is not None else self.odin_id
        url = self._build_url(
            ctx.path, ctx.params, from_page, eff_device_id, eff_verify_fp, eff_odin_id
        )
        if sign:
            url = self.signer.sign(url, body=ctx.body or "")

        try:
            r = self._send_once(ctx.method, url, ctx.headers, ctx.body)
        except (CurlError, OSError) as exc:
            if _rate_retry < self.max_retries and retry_error(exc, repeatable=repeatable):
                if self.proxy_pool is not None:
                    self.set_proxy(self.proxy_pool.next())
                self._backoff_sleep(_rate_retry)
                return _retry(rate_retry=_rate_retry + 1)
            return _fail(exceptions.NetworkError(f"{ctx.method} {ctx.path} transport error: {exc}"))

        self._ingest_set_cookie(r)
        self._emit_after(ctx, r)

        if r.status_code in (401, 403):
            return _fail(exceptions.AuthError(f"{r.status_code}: {r.text[:200]}"))

        if r.status_code in TRANSIENT_HTTP_STATUSES:
            if _rate_retry < self.max_retries and retry_status(
                r.status_code, repeatable=repeatable
            ):
                if self.proxy_pool is not None:
                    self.set_proxy(self.proxy_pool.next())
                self._backoff_sleep(_rate_retry)
                return _retry(rate_retry=_rate_retry + 1)
            if r.status_code == 429:
                return _fail(exceptions.RateLimited("429 from server"))
            return _fail(
                exceptions.NetworkError(f"server error {r.status_code}: {r.text[:200]}")
            )

        if self._is_token_reject(r):
            if _retried:
                return _fail(
                    exceptions.SignatureError(
                        "200 with empty body — signature rejected after refresh retry. "
                        "msToken expired or session invalid."
                    )
                )
            with self._refresh_lock:
                if self.proxy_pool is not None and self.proxy_pool.strategy == "on_error":
                    self.set_proxy(self.proxy_pool.next())
                if self.ms_token == ms_before and self._on_refresh is not None:
                    self._on_refresh()
                if self.ms_token and self.ms_token == ms_before:
                    self._clear_ms_token()
            return _retry(retried=True)

        if not r.text.startswith(("{", "[")):
            return _fail(
                exceptions.InvalidResponse(
                    f"non-JSON body (status {r.status_code}): {r.text[:200]}"
                )
            )

        try:
            payload = r.json()
        except Exception as e:
            return _fail(exceptions.InvalidResponse(f"JSON parse failed: {e}"))

        if isinstance(payload, dict) and payload.get("verify_center_decision_conf"):
            return _fail(
                exceptions.CaptchaRequired(
                    f"TikTok requested CAPTCHA verification on {ctx.path}"
                )
            )
        if acting is not None:
            acting.saw_answer(path, req_params, payload)
        return payload

    def close(self) -> None:
        self.closed = True
        with self._session_lock:
            self.session.close()
