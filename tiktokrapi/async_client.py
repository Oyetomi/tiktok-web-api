"""Native asynchronous TikTok client backed by `curl_cffi.requests.AsyncSession`
and the shared Sans-I/O `endpoints/` specs.

Supports two modes transparently:
  1. Native async mode (default): uses `AsyncHttpClient` + `AsyncServiceRegistry`
     for true non-blocking HTTP/2 I/O without thread-pool bottlenecks.
  2. Sync-adapter mode (`_sync_client=...`): wraps an existing sync `Client` (or
     test stub) behind a per-client `asyncio.Lock` + `asyncio.to_thread`.
"""
from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import config, exceptions
from ._browser import app_language, page_details
from ._direct_engine import DirectEvent
from .async_http import AsyncHttpClient
from .auth.cdp import harvest_cdp_settings
from .auth.ticketguard import TicketGuard
from .endpoints import users as ep_users
from .im_proto import IMResponse
from .live import AsyncDirectListener, AsyncLiveListener
from .pacing import DEFAULT_LIMITS, ActionLimits, ActionPacer, saved_history
from .plugins import (
    FileSessionStore,
    ProxyPool,
    RequestContext,
    SessionStore,
    SignerProtocol,
)
from .services.async_ import AsyncServiceRegistry
from .settings import ActionHistory, ClientSettings, DeviceProfile
from .signer import NodeSigner, Signer
from .types import (
    AccountAnalytics,
    Collection,
    Comment,
    Effect,
    ExploreCategory,
    HashtagDetail,
    LiveGift,
    LiveRoom,
    Music,
    Playlist,
    SearchSuggestion,
    User,
    Video,
    VideoAnalytics,
)
from .utils import random_device_id
from .webcast_proto import LiveEvent, WebcastFetchResult

if TYPE_CHECKING:
    from . import Client


class AsyncClient:
    """Native async TikTok client with full static typing and composable `services`.

    Usage:
        async with await AsyncClient.from_settings_async("settings.json") as cl:
            user = await cl.user_detail(unique_id="khaby.lame")
            async for video in cl.iter_user_posts("@khaby.lame", amount=10):
                print(video.url)
    """

    def __init__(
        self,
        cookies: dict[str, str] | None = None,
        *,
        settings: ClientSettings | None = None,
        device: DeviceProfile | None = None,
        device_id: str | None = None,
        verify_fp: str | None = None,
        odin_id: str | None = None,
        proxy: str | None = None,
        proxy_pool: ProxyPool | None = None,
        delay_range: tuple[float, float] | None = None,
        action_limits: ActionLimits | None = DEFAULT_LIMITS,
        max_retries: int = 0,
        backoff_base: float = 1.0,
        im_host: str | None = None,
        handle_exception: Callable[[RequestContext, Exception], Any] | None = None,
        ua: str | None = None,
        node_path: str = "node",
        signer: SignerProtocol | None = None,
        store: SessionStore | None = None,
        plugins: list[Any] | None = None,
        session_path: Path | None = None,
        settings_path: Path | None = None,
        warmup: bool = True,
        _sync_client: Client | None = None,
    ):
        self._sync_adapter: Client | None = _sync_client
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None
        self._needs_warmup = False
        self._plugins: list[Any] = []

        if _sync_client is not None:
            return

        loaded_from_store = store.load() if (store is not None and settings is None) else None
        base = (
            settings.model_copy(deep=True)
            if settings is not None
            else (loaded_from_store.model_copy(deep=True) if loaded_from_store else ClientSettings())
        )
        merged_cookies = dict(base.cookies)
        if cookies:
            merged_cookies.update(cookies)

        self.device = (device or base.device).model_copy()
        if ua is not None:
            self.device = self.device.with_ua(ua)

        self.cookies = merged_cookies
        self.device_id = device_id or base.device_id or random_device_id()
        self._own_device_id = device_id is not None
        self.verify_fp = verify_fp or base.verify_fp or self.cookies.get("s_v_web_id", "")
        self.odin_id = odin_id or base.odin_id or ""
        self.im_host = im_host or base.im_host
        self.proxy_pool = proxy_pool
        self.proxy = (
            proxy_pool.current if proxy_pool else (proxy if proxy is not None else base.proxy)
        )
        self.delay_range = delay_range if delay_range is not None else base.delay_range
        self.ua = self.device.ua
        self.session_path = Path(session_path) if session_path else None
        self.settings_path = Path(settings_path) if settings_path else None
        self.store: SessionStore | None = store or (
            FileSessionStore(self.settings_path) if self.settings_path else None
        )
        self.ticket_guard = TicketGuard(
            private_key_pem=base.ticket_guard_private_key_pem,
            ticket=base.ticket_guard_ticket,
            ts_sign=base.ticket_guard_ts_sign,
        )
        self._owns_signer = signer is None
        self.signer: SignerProtocol = (
            signer
            if signer is not None
            else (
                NodeSigner(self.ua, node_path=node_path)
                if node_path != "node"
                else Signer(self.ua)
            )
        )

        def on_change(updated_cookies: dict[str, str]) -> None:
            self.cookies = dict(updated_cookies)
            self._persist_state()

        self.http = AsyncHttpClient(
            self.cookies,
            self.signer,
            proxy=self.proxy,
            proxy_pool=self.proxy_pool,
            ua=self.ua,
            on_cookie_change=on_change,
            device=self.device,
            delay_range=self.delay_range,
            on_refresh=self._warmup,
            max_retries=max_retries,
            backoff_base=backoff_base,
            handle_exception=handle_exception,
            device_id=self.device_id,
            verify_fp=self.verify_fp,
            odin_id=self.odin_id or None,
        )
        self.actions = ActionPacer(
            action_limits, base.actions, load=self._saved_actions, save=lambda: self._persist_state(merge=False)
        )
        self.http.actions = self.actions
        self.cookies = self.http.cookies
        self.device = self.http.device  # one object, so that set_locale() reaches every request
        self.services = AsyncServiceRegistry.from_http(
            self.http,
            get_im_host=lambda: self.im_host,
            get_device_id=lambda: self.device_id,
            get_device=lambda: self.device,
            get_ua=lambda: self.ua,
        )
        self._needs_warmup = bool(warmup)

        for plugin in plugins or []:
            self.use(plugin)

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    @property
    def sync(self) -> Client | None:
        """Return the wrapped sync `Client` when constructed in adapter mode (`_sync_client=...`)."""
        return self._sync_adapter

    # --- Constructors -----------------------------------------------------------------------

    @classmethod
    async def create(cls, *args: Any, warmup: bool = True, **kwargs: Any) -> AsyncClient:
        """Non-blocking native async constructor — spawns signer in a thread and warms up async."""
        client = await asyncio.to_thread(cls, *args, warmup=False, **kwargs)
        if warmup:
            await client._warmup()
        return client

    @classmethod
    async def from_settings_async(
        cls,
        path: str | Path,
        *,
        proxy: str | None = None,
        delay_range: tuple[float, float] | None = None,
        node_path: str = "node",
        persist: bool = True,
        warmup: bool = True,
        **kwargs: Any,
    ) -> AsyncClient:
        p = Path(path)
        settings = await asyncio.to_thread(ClientSettings.load, p)
        return await cls.create(
            settings=settings,
            proxy=proxy,
            delay_range=delay_range,
            node_path=node_path,
            settings_path=p if persist else None,
            warmup=warmup,
            **kwargs,
        )

    @classmethod
    async def from_session_async(
        cls,
        path: str | Path,
        *,
        persist: bool = True,
        warmup: bool = True,
        **kwargs: Any,
    ) -> AsyncClient:
        p = Path(path)
        settings = await asyncio.to_thread(ClientSettings.load, p)
        raw = json.loads(await asyncio.to_thread(p.read_text))
        is_settings_file = isinstance(raw, dict) and (
            "device" in raw or "device_id" in raw or "version" in raw
        )
        return await cls.create(
            settings=settings,
            settings_path=p if (persist and is_settings_file) else None,
            session_path=p if (persist and not is_settings_file) else None,
            warmup=warmup,
            **kwargs,
        )

    @classmethod
    async def from_cdp_async(
        cls,
        cdp_url: str = "http://127.0.0.1:9222",
        *,
        save_settings: str | Path | None = None,
        require_sessionid: bool = True,
        warmup: bool = False,
        **kwargs: Any,
    ) -> AsyncClient:
        settings = await asyncio.to_thread(
            harvest_cdp_settings, cdp_url, require_sessionid=require_sessionid
        )
        settings_path = Path(save_settings) if save_settings else None
        if settings_path:
            await asyncio.to_thread(settings.dump, settings_path)
        return await cls.create(
            settings=settings,
            settings_path=settings_path,
            warmup=warmup,
            **kwargs,
        )

    @classmethod
    def from_settings(
        cls,
        path: str | Path,
        *,
        proxy: str | None = None,
        delay_range: tuple[float, float] | None = None,
        node_path: str = "node",
        persist: bool = True,
        warmup: bool = True,
        **kwargs: Any,
    ) -> AsyncClient:
        p = Path(path)
        settings = ClientSettings.load(p)
        return cls(
            settings=settings,
            proxy=proxy,
            delay_range=delay_range,
            node_path=node_path,
            settings_path=p if persist else None,
            warmup=warmup,
            **kwargs,
        )

    @classmethod
    def from_session(
        cls,
        path: str | Path,
        *,
        persist: bool = True,
        warmup: bool = True,
        **kwargs: Any,
    ) -> AsyncClient:
        p = Path(path)
        settings = ClientSettings.load(p)
        raw = json.loads(p.read_text())
        is_settings_file = isinstance(raw, dict) and (
            "device" in raw or "device_id" in raw or "version" in raw
        )
        return cls(
            settings=settings,
            settings_path=p if (persist and is_settings_file) else None,
            session_path=p if (persist and not is_settings_file) else None,
            warmup=warmup,
            **kwargs,
        )

    @classmethod
    def from_cdp(
        cls,
        cdp_url: str = "http://127.0.0.1:9222",
        *,
        save_settings: str | Path | None = None,
        require_sessionid: bool = True,
        warmup: bool = False,
        **kwargs: Any,
    ) -> AsyncClient:
        settings = harvest_cdp_settings(cdp_url, require_sessionid=require_sessionid)
        settings_path = Path(save_settings) if save_settings else None
        if settings_path:
            settings.dump(settings_path)
        return cls(
            settings=settings,
            settings_path=settings_path,
            warmup=warmup,
            **kwargs,
        )

    # --- Configuration, plugins & lifecycle -------------------------------------------------

    def _saved_actions(self) -> ActionHistory | None:
        """What other scripts using the same login have done since."""
        return saved_history(self.store.load(), self.http.cookies) if self.store is not None else None

    def _persist_state(self, *, merge: bool = True) -> None:
        from . import _atomic_write_session

        if merge:
            self.actions.sync()
        if self.store is not None:
            self.store.save(ClientSettings.model_validate(self.get_settings()))
        elif self.settings_path:
            self.dump_settings(self.settings_path)
        elif self.session_path:
            _atomic_write_session(self.session_path, self.cookies)

    async def _warmup(self) -> None:
        if self._sync_adapter is not None:
            return
        old_ms = self.http.ms_token
        try:
            r = await self.http.raw_request(
                "GET",
                f"{config.API_BASE}/foryou",
                headers={"User-Agent": self.ua, "Accept": "text/html,application/xhtml+xml"},
                timeout=config.DEFAULT_TIMEOUT,
                ingest_cookies=False,
                retry_transient=False,
            )
            rotated = await self.http._ingest_set_cookie(r)
            if old_ms and not rotated:
                self.http._clear_ms_token()
                self.cookies.pop("msToken", None)
            self._learn_from_page(r.text)
        except Exception:
            pass
        finally:
            self._needs_warmup = False

    def _learn_from_page(self, html: str) -> None:
        """Use the device ID and region that TikTok gave this browser, as its website does."""
        page = page_details(html)
        if not page.device_id:
            return
        if self._own_device_id:
            page = page._replace(device_id=self.device_id, device_id_created="")
        self.http.page = page
        if page.device_id != self.device_id:
            self.device_id = self.http.device_id = page.device_id
            self._persist_state()

    def use(self, plugin: Any) -> AsyncClient:
        if self._sync_adapter is not None:
            self._sync_adapter.use(plugin)
            return self
        if plugin not in self._plugins:
            self._plugins.append(plugin)
            self.http.attach_plugin(plugin)
            fn = getattr(plugin, "on_attach", None)
            if callable(fn):
                fn(self)
        return self

    def detach(self, plugin: Any) -> AsyncClient:
        if self._sync_adapter is not None:
            self._sync_adapter.detach(plugin)
            return self
        if plugin in self._plugins:
            self._plugins.remove(plugin)
            self.http.detach_plugin(plugin)
            fn = getattr(plugin, "on_detach", None)
            if callable(fn):
                fn(self)
        return self

    def set_signer(self, signer: SignerProtocol, *, close_previous: bool = True) -> None:
        if self._sync_adapter is not None:
            self._sync_adapter.set_signer(signer, close_previous=close_previous)
            return
        prev = self.signer
        prev_owned = self._owns_signer
        self.signer = signer
        self._owns_signer = False
        self.http.signer = signer
        if close_previous and prev_owned and prev is not signer:
            prev.close()

    def set_store(self, store: SessionStore | None) -> None:
        if self._sync_adapter is not None:
            self._sync_adapter.set_store(store)
            return
        self.store = store

    def set_proxy(self, proxy: str | None) -> None:
        if self._sync_adapter is not None:
            self._sync_adapter.set_proxy(proxy)
            return
        self.proxy = proxy
        self.http.set_proxy(proxy)

    def set_proxy_pool(self, pool: ProxyPool | None) -> None:
        if self._sync_adapter is not None:
            self._sync_adapter.set_proxy_pool(pool)
            return
        self.proxy_pool = pool
        self.proxy = pool.current if pool else None
        self.http.set_proxy_pool(pool)

    def set_device(self, device: DeviceProfile) -> None:
        if self._sync_adapter is not None:
            self._sync_adapter.set_device(device)
            return
        self.http.use_device(device)
        self.device, self.ua = self.http.device, self.http.ua
        self.signer.ua = self.ua

    def set_locale(
        self, language: str, *, region: str | None = None, tz_name: str | None = None
    ) -> None:
        if self._sync_adapter is not None:
            self._sync_adapter.set_locale(language, region=region, tz_name=tz_name)
            return
        self.device.browser_language = language
        self.device.app_language = self.device.webcast_language = app_language(language)
        if region is not None:
            self.device.region = region
            self.device.priority_region = region
        if tz_name is not None:
            self.device.tz_name = tz_name

    def get_settings(self) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return self._sync_adapter.get_settings()
        return ClientSettings(
            cookies=dict(self.http.cookies),
            device=self.device.model_copy(),
            device_id=self.device_id,
            verify_fp=self.verify_fp,
            odin_id=self.odin_id,
            proxy=self.proxy,
            delay_range=self.delay_range,
            im_host=self.im_host,
            ticket_guard_private_key_pem=self.ticket_guard.private_key_pem,
            ticket_guard_ticket=self.ticket_guard.ticket,
            ticket_guard_ts_sign=self.ticket_guard.ts_sign,
            actions=self.actions.history,
        ).model_dump(mode="json")

    def set_settings(self, settings: dict[str, Any] | ClientSettings) -> ClientSettings:
        if self._sync_adapter is not None:
            return self._sync_adapter.set_settings(settings)
        parsed = (
            settings
            if isinstance(settings, ClientSettings)
            else ClientSettings.model_validate(settings)
        )
        self.cookies = dict(parsed.cookies)
        self.device_id = parsed.device_id
        self.verify_fp = parsed.verify_fp or self.cookies.get("s_v_web_id", "")
        self.odin_id = parsed.odin_id
        if saved_history(parsed, self.http.cookies) is None:  # another account, with its own history
            self.actions.history = parsed.actions.model_copy(deep=True)
        else:
            self.actions.merge(parsed.actions)
        self.delay_range = parsed.delay_range
        self.im_host = parsed.im_host
        self.ticket_guard = TicketGuard(
            private_key_pem=parsed.ticket_guard_private_key_pem,
            ticket=parsed.ticket_guard_ticket,
            ts_sign=parsed.ticket_guard_ts_sign,
        )
        self.set_device(parsed.device)
        self.http.cookies = self.cookies
        self.http._sync_session_cookies(self.cookies)
        self.http.delay_range = self.delay_range
        self.http.device_id = self.device_id
        self.http.verify_fp = self.verify_fp
        self.http.odin_id = self.odin_id or None
        self.http.set_proxy(parsed.proxy)
        self.proxy = parsed.proxy
        return parsed

    def dump_settings(self, path: str | Path) -> Path:
        if self._sync_adapter is not None:
            return self._sync_adapter.dump_settings(path)
        if Path(path).exists():  # keep the history of an account that is logging in again
            with contextlib.suppress(OSError, ValueError):
                self.actions.merge(saved_history(ClientSettings.load(path), self.http.cookies))
        return ClientSettings.model_validate(self.get_settings()).dump(path)

    def load_settings(self, path: str | Path) -> ClientSettings:
        if self._sync_adapter is not None:
            return self._sync_adapter.load_settings(path)
        return self.set_settings(ClientSettings.load(path))

    # --- Sync-adapter bridge helpers --------------------------------------------------------

    @staticmethod
    def _filter_adapter_kwargs(
        fn: Callable[..., Any], kwargs: dict[str, Any]
    ) -> dict[str, Any]:
        if not kwargs:
            return kwargs
        sig = inspect.signature(fn)
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
            return kwargs
        return {k: v for k, v in kwargs.items() if k in sig.parameters}

    async def _call_adapter(self, name: str, *args: Any, **kwargs: Any) -> Any:
        assert self._sync_adapter is not None
        fn = getattr(self._sync_adapter, name)
        call_kw = self._filter_adapter_kwargs(fn, kwargs)
        async with self._get_lock():
            return await asyncio.to_thread(fn, *args, **call_kw)

    async def _iter_adapter(self, name: str, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        assert self._sync_adapter is not None
        fn = getattr(self._sync_adapter, name)
        call_kw = self._filter_adapter_kwargs(fn, kwargs)
        async with self._get_lock():
            it = await asyncio.to_thread(fn, *args, **call_kw)
        if not inspect.isgenerator(it) and not hasattr(it, "__next__"):
            for item in it:
                yield item
            return
        sentinel = object()
        while True:
            async with self._get_lock():
                item = await asyncio.to_thread(next, it, sentinel)
            if item is sentinel:
                break
            yield item

    async def _run_in_sync_bridge(self, fn_name: str, *args: Any, **kwargs: Any) -> Any:
        """Run complex multi-step sync flows (login, upload) in a worker thread and sync state back."""
        if self._sync_adapter is not None:
            return await self._call_adapter(fn_name, *args, **kwargs)
        from . import Client as SyncClient

        def _exec() -> tuple[Any, dict[str, Any]]:
            bridge = SyncClient(
                settings=ClientSettings.model_validate(self.get_settings()),
                signer=self.signer,
                warmup=False,
            )
            bridge.actions = bridge.http.actions = self.actions  # one account, one history
            try:
                res = getattr(bridge, fn_name)(*args, **kwargs)
                return res, bridge.get_settings()
            finally:
                bridge.close()

        async with self._get_lock():
            result, updated = await asyncio.to_thread(_exec)
        self.set_settings(updated)
        self._persist_state()
        return result

    def __getattr__(self, name: str) -> Any:
        if self._sync_adapter is not None:
            attr = getattr(self._sync_adapter, name)
            if not callable(attr):
                return attr
            if name.startswith("iter_"):
                return lambda *a, **kw: self._iter_adapter(name, *a, **kw)
            return lambda *a, **kw: self._call_adapter(name, *a, **kw)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    # --- Auth & Account ---------------------------------------------------------------------

    async def login(self, username: str, password: str, **kwargs: Any) -> dict[str, Any]:
        return await self._run_in_sync_bridge("login", username, password, **kwargs)

    async def login_qr(self, **kwargs: Any) -> dict[str, Any]:
        return await self._run_in_sync_bridge("login_qr", **kwargs)

    async def login_email_code(self, email: str, **kwargs: Any) -> dict[str, Any]:
        return await self._run_in_sync_bridge("login_email_code", email, **kwargs)

    async def login_by_sessionid(self, sessionid: str, *, verify: bool = True) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("login_by_sessionid", sessionid, verify=verify)
        sid = sessionid.strip()
        if not sid:
            raise ValueError("sessionid must be non-empty")
        self.cookies["sessionid"] = sid
        self.http.cookies["sessionid"] = sid
        self.http._sync_session_cookies(self.http.cookies)
        await self._warmup()
        info = await self.account_info() if verify else {}
        if verify and info.get("message") != "success":
            raise exceptions.AuthError(f"sessionid rejected by account_info: {info}")
        self._persist_state()
        return info

    async def account_info(self) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("account_info")
        return await self.services.users.account_info()

    async def account_settings(self) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("account_settings")
        return await self.services.users.account_settings()

    async def is_session_valid(self) -> bool:
        if self._sync_adapter is not None:
            return bool(await self._call_adapter("is_session_valid"))
        if not self.http.is_logged_in:
            return False
        try:
            info = await self.account_info()
            data = info.get("data") or {}
            return info.get("message") == "success" and bool(
                data.get("user_id") or data.get("sec_user_id")
            )
        except Exception:
            return False

    async def me(self) -> User:
        if self._sync_adapter is not None:
            return await self._call_adapter("me")
        return await self.services.users.me()

    async def notifications(
        self,
        *,
        group_list: str = ep_users.ACTIVITY_NOTICES,
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("notifications", group_list=group_list)
        return await self.services.users.notifications(group_list=group_list)

    async def notification_counts(self, *, source: int = 1) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("notification_counts", source=source)
        return await self.services.users.notification_counts(source=source)

    # --- Account ----------------------------------------------------------------------------

    async def set_private(self, private: bool = True, *, check: bool = False) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("set_private", private, check=check)
        return await self.services.account.set_private(private, check=check)

    async def block(self, user: str, *, check: bool = False) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("block", user, check=check)
        return await self.services.account.block(user, check=check)

    async def unblock(self, user: str, *, check: bool = False) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("unblock", user, check=check)
        return await self.services.account.unblock(user, check=check)

    async def accept_follow_request(self, user: str, *, check: bool = False) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("accept_follow_request", user, check=check)
        return await self.services.account.accept_follow_request(user, check=check)

    async def decline_follow_request(self, user: str, *, check: bool = False) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("decline_follow_request", user, check=check)
        return await self.services.account.decline_follow_request(user, check=check)

    # --- Analytics --------------------------------------------------------------------------

    async def account_analytics(self, *, days: int = 7) -> AccountAnalytics:
        if self._sync_adapter is not None:
            return await self._call_adapter("account_analytics", days=days)
        return await self.services.analytics.account(days=days)

    async def video_analytics(self, video_id_or_url: str) -> VideoAnalytics:
        if self._sync_adapter is not None:
            return await self._call_adapter("video_analytics", video_id_or_url)
        return await self.services.analytics.video(video_id_or_url)

    async def insights(self, requests: Iterable[dict[str, Any]], *, tz_offset: int = 0) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("insights", requests, tz_offset=tz_offset)
        return await self.services.analytics.insights(requests, tz_offset=tz_offset)

    # --- Users ------------------------------------------------------------------------------

    async def user_detail(
        self, *, unique_id: str | None = None, sec_uid: str | None = None
    ) -> User:
        if self._sync_adapter is not None:
            return await self._call_adapter("user_detail", unique_id=unique_id, sec_uid=sec_uid)
        return await self.services.users.detail(unique_id=unique_id, sec_uid=sec_uid)

    async def user_info_by_username(self, username: str) -> User:
        return await self.user_detail(unique_id=username)

    async def user_id_from_username(self, username: str) -> str:
        if self._sync_adapter is not None:
            return await self._call_adapter("user_id_from_username", username)
        return await self.services.users.user_id_from_username(username)

    async def user_sec_uid(self, username: str) -> str:
        if self._sync_adapter is not None:
            return await self._call_adapter("user_sec_uid", username)
        return await self.services.users.resolve_sec_uid(username)

    async def user_posts(
        self, sec_uid: str, *, count: int = 16, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("user_posts", sec_uid, count=count, cursor=cursor)
        return await self.services.users.posts(sec_uid, count=count, cursor=cursor)

    def iter_user_posts(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        if self._sync_adapter is not None:
            kw: dict[str, Any] = {"amount": amount}
            if page_size != 30:
                kw["page_size"] = page_size
            if max_pages is not None:
                kw["max_pages"] = max_pages
            return self._iter_adapter("iter_user_posts", user_or_sec_uid, **kw)
        return self.services.users.iter_posts(
            user_or_sec_uid, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def user_reposts(
        self, sec_uid: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("user_reposts", sec_uid, count=count, cursor=cursor)
        return await self.services.users.reposts(sec_uid, count=count, cursor=cursor)

    async def user_upvotes(
        self,
        user_id_or_username: str,
        *,
        offset: int = 0,
        count: int = 30,
        scene: int = 0,
    ) -> tuple[list[Video], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "user_upvotes", user_id_or_username, offset=offset, count=count, scene=scene
            )
        return await self.services.users.upvotes(
            user_id_or_username, offset=offset, count=count, scene=scene
        )

    async def video_reposters(
        self,
        aweme_id: str,
        *,
        cursor: int = 0,
        count: int = 20,
        scene: int = 0,
    ) -> tuple[list[User], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "video_reposters", aweme_id, cursor=cursor, count=count, scene=scene
            )
        return await self.services.users.video_reposters(
            aweme_id, cursor=cursor, count=count, scene=scene
        )

    def iter_video_reposters(
        self,
        aweme_id: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> AsyncIterator[User]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_video_reposters",
                aweme_id,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.users.iter_video_reposters(
            aweme_id, amount=amount, page_size=page_size, max_pages=max_pages
        )

    def iter_user_reposts(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_user_reposts",
                user_or_sec_uid,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.users.iter_reposts(
            user_or_sec_uid, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def user_liked(
        self, sec_uid: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("user_liked", sec_uid, count=count, cursor=cursor)
        return await self.services.users.liked(sec_uid, count=count, cursor=cursor)

    def iter_user_liked(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_user_liked",
                user_or_sec_uid,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.users.iter_liked(
            user_or_sec_uid, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def user_saved(
        self, sec_uid: str | None = None, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("user_saved", sec_uid, count=count, cursor=cursor)
        return await self.services.users.saved(sec_uid, count=count, cursor=cursor)

    def iter_user_saved(
        self,
        sec_uid: str | None = None,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_user_saved",
                sec_uid,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.users.iter_saved(
            sec_uid, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def user_followers(
        self, sec_uid: str, *, count: int = 30, min_cursor: int = 0, max_cursor: int = 0
    ) -> tuple[list[User], int, int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "user_followers",
                sec_uid,
                count=count,
                min_cursor=min_cursor,
                max_cursor=max_cursor,
            )
        return await self.services.users.followers(
            sec_uid, count=count, min_cursor=min_cursor, max_cursor=max_cursor
        )

    def iter_user_followers(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[User]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_user_followers",
                user_or_sec_uid,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.users.iter_followers(
            user_or_sec_uid, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def user_following(
        self, sec_uid: str, *, count: int = 30, min_cursor: int = 0, max_cursor: int = 0
    ) -> tuple[list[User], int, int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "user_following",
                sec_uid,
                count=count,
                min_cursor=min_cursor,
                max_cursor=max_cursor,
            )
        return await self.services.users.following(
            sec_uid, count=count, min_cursor=min_cursor, max_cursor=max_cursor
        )

    def iter_user_following(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[User]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_user_following",
                user_or_sec_uid,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.users.iter_following(
            user_or_sec_uid, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def blocked_users(self, *, count: int = 20, offset: int = 0) -> tuple[list[User], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("blocked_users", count=count, offset=offset)
        return await self.services.users.blocked(count=count, offset=offset)

    def iter_blocked_users(
        self, *, amount: int = 0, page_size: int = 20, max_pages: int | None = None
    ) -> AsyncIterator[User]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_blocked_users", amount=amount, page_size=page_size, max_pages=max_pages
            )
        return self.services.users.iter_blocked(amount=amount, page_size=page_size, max_pages=max_pages)

    async def follow_requests(self, *, count: int = 20, max_time: int = 0) -> tuple[list[User], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("follow_requests", count=count, max_time=max_time)
        return await self.services.users.follow_requests(count=count, max_time=max_time)

    def iter_follow_requests(
        self, *, amount: int = 0, page_size: int = 20, max_pages: int | None = None
    ) -> AsyncIterator[User]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_follow_requests", amount=amount, page_size=page_size, max_pages=max_pages
            )
        return self.services.users.iter_follow_requests(
            amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def user_collections(
        self, sec_uid: str | None = None, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Collection], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("user_collections", sec_uid, count=count, cursor=cursor)
        return await self.services.users.collections(sec_uid, count=count, cursor=cursor)

    def iter_user_collections(
        self,
        sec_uid: str | None = None,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Collection]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_user_collections", sec_uid, amount=amount, page_size=page_size, max_pages=max_pages
            )
        return self.services.users.iter_collections(
            sec_uid, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def collection_videos(
        self, collection_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("collection_videos", collection_id, count=count, cursor=cursor)
        return await self.services.users.collection_videos(collection_id, count=count, cursor=cursor)

    def iter_collection_videos(
        self,
        collection_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_collection_videos", collection_id, amount=amount, page_size=page_size, max_pages=max_pages
            )
        return self.services.users.iter_collection_videos(
            collection_id, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def user_playlists(
        self, sec_uid: str, *, count: int = 20, cursor: int = 0
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("user_playlists", sec_uid, count=count, cursor=cursor)
        return await self.services.users.playlists(sec_uid, count=count, cursor=cursor)

    async def user_playlists_typed(
        self, sec_uid: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Playlist], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "user_playlists_typed", sec_uid, count=count, cursor=cursor
            )
        return await self.services.users.playlists_typed(sec_uid, count=count, cursor=cursor)

    def iter_user_playlists(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> AsyncIterator[Playlist]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_user_playlists",
                user_or_sec_uid,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.users.iter_playlists(
            user_or_sec_uid, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def playlist_videos(
        self, mix_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("playlist_videos", mix_id, count=count, cursor=cursor)
        return await self.services.users.playlist_videos(mix_id, count=count, cursor=cursor)

    def iter_playlist_videos(
        self,
        mix_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_playlist_videos",
                mix_id,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.users.iter_playlist_videos(
            mix_id, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def user_stories(
        self, user_id_or_username: str, *, count: int = 10, cursor: int = 0
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "user_stories", user_id_or_username, count=count, cursor=cursor
            )
        return await self.services.users.stories(user_id_or_username, count=count, cursor=cursor)

    # --- Feeds & Media ----------------------------------------------------------------------

    async def fyp(self, *, count: int = 6) -> list[Video]:
        if self._sync_adapter is not None:
            return await self._call_adapter("fyp", count=count)
        return await self.services.feeds.fyp(count=count)

    async def preload(self, *, count: int = 3) -> list[Video]:
        if self._sync_adapter is not None:
            return await self._call_adapter("preload", count=count)
        return await self.services.feeds.preload(count=count)

    async def following_feed(self, *, count: int = 12) -> list[Video]:
        if self._sync_adapter is not None:
            return await self._call_adapter("following_feed", count=count)
        return await self.services.feeds.following_feed(count=count)

    async def explore_categories(self) -> list[ExploreCategory]:
        if self._sync_adapter is not None:
            return await self._call_adapter("explore_categories")
        return await self.services.feeds.explore_categories()

    async def explore(
        self, category_type: int | str = 120, *, count: int = 16
    ) -> tuple[list[Video], bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("explore", category_type, count=count)
        return await self.services.feeds.explore(category_type, count=count)

    async def resolve_video_id(self, video_id_or_url: str) -> str:
        if self._sync_adapter is not None:
            return await self._call_adapter("resolve_video_id", video_id_or_url)
        return await self.services.feeds.resolve_video_id(video_id_or_url)

    async def related(self, aweme_id: str, *, count: int = 16) -> list[Video]:
        if self._sync_adapter is not None:
            return await self._call_adapter("related", aweme_id, count=count)
        return await self.services.feeds.related(aweme_id, count=count)

    async def video_info(self, video_id_or_url: str) -> Video:
        if self._sync_adapter is not None:
            return await self._call_adapter("video_info", video_id_or_url)
        return await self.services.feeds.video_info(video_id_or_url)

    async def video_download(
        self, video_id_or_url: str, folder: str | Path = ".", **kwargs: Any
    ) -> Path:
        if self._sync_adapter is not None:
            return await self._call_adapter("video_download", video_id_or_url, folder, **kwargs)
        return await self.services.feeds.video_download(video_id_or_url, folder, **kwargs)

    async def video_download_by_url(
        self, url: str, folder: str | Path = ".", **kwargs: Any
    ) -> Path:
        return await self.video_download(url, folder, **kwargs)

    async def photo_download(
        self, video_id_or_url: str, folder: str | Path = ".", **kwargs: Any
    ) -> list[Path]:
        if self._sync_adapter is not None:
            return await self._call_adapter("photo_download", video_id_or_url, folder, **kwargs)
        return await self.services.feeds.photo_download(video_id_or_url, folder, **kwargs)

    async def video_subtitles(
        self, video_id_or_url: str, **kwargs: Any
    ) -> tuple[str, str]:
        if self._sync_adapter is not None:
            return await self._call_adapter("video_subtitles", video_id_or_url, **kwargs)
        return await self.services.feeds.subtitles(video_id_or_url, **kwargs)

    async def video_transcript(
        self, video_id_or_url: str, *, language: str | None = None
    ) -> str:
        if self._sync_adapter is not None:
            return await self._call_adapter("video_transcript", video_id_or_url, language=language)
        return await self.services.feeds.transcript(video_id_or_url, language=language)

    # --- Search, Hashtags, Music ------------------------------------------------------------

    async def search(self, keyword: str, *, cursor: int = 0, count: int = 12) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("search", keyword, cursor=cursor, count=count)
        return await self.services.search.general(keyword, cursor=cursor, count=count)

    async def search_videos(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[Video], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("search_videos", keyword, cursor=cursor, count=count)
        return await self.services.search.videos(keyword, cursor=cursor, count=count)

    def iter_search_videos(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_search_videos",
                keyword,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.search.iter_videos(
            keyword, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def search_users(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("search_users", keyword, cursor=cursor, count=count)
        return await self.services.search.users_raw(keyword, cursor=cursor, count=count)

    async def search_users_typed(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[User], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "search_users_typed", keyword, cursor=cursor, count=count
            )
        return await self.services.search.users(keyword, cursor=cursor, count=count)

    def iter_search_users(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> AsyncIterator[User]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_search_users",
                keyword,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.search.iter_users(
            keyword, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def search_suggest(self, keyword: str) -> list[SearchSuggestion]:
        if self._sync_adapter is not None:
            return await self._call_adapter("search_suggest", keyword)
        return await self.services.search.suggest(keyword)

    # --- LIVE / Webcast ---------------------------------------------------------------------

    async def live_user_room(self, unique_id: str, *, source_type: int = 54) -> LiveRoom:
        if self._sync_adapter is not None:
            return await self._call_adapter("live_user_room", unique_id, source_type=source_type)
        return await self.services.live.user_room(unique_id, source_type=source_type)

    async def is_user_live(self, unique_id: str) -> bool:
        if self._sync_adapter is not None:
            return bool(await self._call_adapter("is_user_live", unique_id))
        return await self.services.live.is_live(unique_id)

    async def live_room_info(self, room_id: str) -> LiveRoom:
        if self._sync_adapter is not None:
            return await self._call_adapter("live_room_info", room_id)
        return await self.services.live.room_info(room_id)

    async def live_rooms_info(self, room_ids: str | Iterable[str]) -> dict[str, LiveRoom]:
        if self._sync_adapter is not None:
            return await self._call_adapter("live_rooms_info", room_ids)
        return await self.services.live.rooms_info(room_ids)

    async def live_check_alive(self, room_ids: str | Iterable[str]) -> dict[str, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("live_check_alive", room_ids)
        return await self.services.live.check_alive(room_ids)

    async def live_gift_list(self, room_id: str) -> list[LiveGift]:
        if self._sync_adapter is not None:
            return await self._call_adapter("live_gift_list", room_id)
        return await self.services.live.gift_list(room_id)

    async def live_poll_messages(self, room_id: str, **kwargs: Any) -> WebcastFetchResult:
        if self._sync_adapter is not None:
            return await self._call_adapter("live_poll_messages", room_id, **kwargs)
        return await self.services.live.poll_messages(room_id, **kwargs)

    def iter_live_events(self, room_id: str, **kwargs: Any) -> AsyncIterator[LiveEvent]:
        if self._sync_adapter is not None:
            return self._iter_adapter("iter_live_events", room_id, **kwargs)
        return self.services.live.iter_events(room_id, **kwargs)

    def stream_live_events(
        self, room_id_or_username: str, **kwargs: Any
    ) -> AsyncIterator[LiveEvent]:
        if self._sync_adapter is not None:
            return self._iter_adapter("stream_live_events", room_id_or_username, **kwargs)
        return self.services.live.stream_events(room_id_or_username, **kwargs)

    def live_listener(self, room_id_or_username: str, **options: Any) -> AsyncLiveListener:
        """Handle LIVE events with plain or `async` functions, then `await listener.run()`."""
        return AsyncLiveListener(self, room_id_or_username, **options)

    async def live_send_chat(
        self, room_id: str, content: str, *, check: bool = False
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("live_send_chat", room_id, content, check=check)
        return await self.services.live.send_chat(room_id, content, check=check)

    async def search_live(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[LiveRoom], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("search_live", keyword, cursor=cursor, count=count)
        return await self.services.live.search(keyword, cursor=cursor, count=count)

    def iter_search_live(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> AsyncIterator[LiveRoom]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_search_live",
                keyword,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.live.iter_search(
            keyword, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def hashtag_detail(self, name: str) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("hashtag_detail", name)
        return await self.services.hashtags.detail(name)

    async def hashtag_info(self, name: str) -> HashtagDetail:
        if self._sync_adapter is not None:
            return await self._call_adapter("hashtag_info", name)
        return await self.services.hashtags.info(name)

    async def hashtag_videos(
        self, challenge_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "hashtag_videos", challenge_id, count=count, cursor=cursor
            )
        return await self.services.hashtags.videos(challenge_id, count=count, cursor=cursor)

    def iter_hashtag_videos(
        self,
        challenge_id_or_name: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_hashtag_videos",
                challenge_id_or_name,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.hashtags.iter_videos(
            challenge_id_or_name, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def music_detail(self, music_id: str, *, language: str = "en") -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("music_detail", music_id, language=language)
        return await self.services.music.detail(music_id, language=language)

    async def music_info(self, music_id: str, *, language: str = "en") -> Music:
        if self._sync_adapter is not None:
            return await self._call_adapter("music_info", music_id, language=language)
        return await self.services.music.info(music_id, language=language)

    async def music_download(
        self, music_id: str, folder: str | Path = ".", **kwargs: Any
    ) -> Path:
        if self._sync_adapter is not None:
            return await self._call_adapter("music_download", music_id, folder, **kwargs)
        return await self.services.music.download(music_id, folder, **kwargs)

    async def music_videos(
        self, music_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("music_videos", music_id, count=count, cursor=cursor)
        return await self.services.music.videos(music_id, count=count, cursor=cursor)

    def iter_music_videos(
        self,
        music_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_music_videos",
                music_id,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.music.iter_videos(
            music_id, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def effect_info(self, effect: str) -> Effect:
        """Fetch an effect by ID or link: its name, creator, and how much it is used."""
        if self._sync_adapter is not None:
            return await self._call_adapter("effect_info", effect)
        return await self.services.effects.info(effect)

    async def effect_videos(
        self, effect: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("effect_videos", effect, count=count, cursor=cursor)
        return await self.services.effects.videos(effect, count=count, cursor=cursor)

    def iter_effect_videos(
        self,
        effect: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        options: dict[str, Any] = {"amount": amount, "page_size": page_size, "max_pages": max_pages}
        if self._sync_adapter is not None:
            return self._iter_adapter("iter_effect_videos", effect, **options)
        return self.services.effects.iter_videos(effect, **options)

    # --- Comments & Interactions ------------------------------------------------------------

    async def comments(
        self, aweme_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Comment], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter("comments", aweme_id, count=count, cursor=cursor)
        return await self.services.comments.list(aweme_id, count=count, cursor=cursor)

    def iter_comments(
        self,
        aweme_id: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> AsyncIterator[Comment]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_comments",
                aweme_id,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.comments.iter_list(
            aweme_id, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def comment_replies(
        self, aweme_id: str, comment_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Comment], int, bool]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "comment_replies", aweme_id, comment_id, count=count, cursor=cursor
            )
        return await self.services.comments.replies(
            aweme_id, comment_id, count=count, cursor=cursor
        )

    def iter_comment_replies(
        self,
        aweme_id: str,
        comment_id: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> AsyncIterator[Comment]:
        if self._sync_adapter is not None:
            return self._iter_adapter(
                "iter_comment_replies",
                aweme_id,
                comment_id,
                amount=amount,
                page_size=page_size,
                max_pages=max_pages,
            )
        return self.services.comments.iter_replies(
            aweme_id, comment_id, amount=amount, page_size=page_size, max_pages=max_pages
        )

    async def comment(
        self,
        aweme_id: str,
        text: str,
        *,
        reply_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "comment", aweme_id, text, reply_id=reply_id, check=check
            )
        return await self.services.comments.publish(
            aweme_id, text, reply_id=reply_id, check=check
        )

    async def comment_reply(
        self, aweme_id: str, reply_id: str, text: str, *, check: bool = False
    ) -> dict[str, Any]:
        return await self.comment(aweme_id, text, reply_id=reply_id, check=check)

    async def comment_delete(
        self, *, cid: str, aweme_id: str, check: bool = False
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "comment_delete", cid=cid, aweme_id=aweme_id, check=check
            )
        return await self.services.comments.delete(cid=cid, aweme_id=aweme_id, check=check)

    async def comment_like(
        self, *, cid: str, aweme_id: str, check: bool = False
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "comment_like", cid=cid, aweme_id=aweme_id, check=check
            )
        return await self.services.comments.like(cid=cid, aweme_id=aweme_id, check=check)

    async def comment_unlike(
        self, *, cid: str, aweme_id: str, check: bool = False
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "comment_unlike", cid=cid, aweme_id=aweme_id, check=check
            )
        return await self.services.comments.unlike(cid=cid, aweme_id=aweme_id, check=check)

    async def like(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("like", aweme_id, check=check)
        return await self.services.interact.like(aweme_id, check=check)

    async def unlike(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("unlike", aweme_id, check=check)
        return await self.services.interact.unlike(aweme_id, check=check)

    async def follow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "follow", username, user_id=user_id, sec_user_id=sec_user_id, check=check
            )
        return await self.services.interact.follow(
            username, user_id=user_id, sec_user_id=sec_user_id, check=check
        )

    async def unfollow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "unfollow", username, user_id=user_id, sec_user_id=sec_user_id, check=check
            )
        return await self.services.interact.unfollow(
            username, user_id=user_id, sec_user_id=sec_user_id, check=check
        )

    async def favorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("favorite", aweme_id, sec_uid=sec_uid, check=check)
        return await self.services.interact.favorite(aweme_id, sec_uid=sec_uid, check=check)

    async def unfavorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("unfavorite", aweme_id, sec_uid=sec_uid, check=check)
        return await self.services.interact.unfavorite(aweme_id, sec_uid=sec_uid, check=check)

    async def repost(
        self, aweme_id: str, *, text: str = "", check: bool = False
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("repost", aweme_id, text=text, check=check)
        return await self.services.interact.repost(aweme_id, text=text, check=check)

    async def unrepost(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("unrepost", aweme_id, check=check)
        return await self.services.interact.unrepost(aweme_id, check=check)

    # --- Uploads & Direct Messages ----------------------------------------------------------

    async def upload(
        self, video_path: str | Path, caption: str = "", **kwargs: Any
    ) -> dict[str, Any]:
        return await self._run_in_sync_bridge("upload", video_path, caption, **kwargs)

    async def photo_upload(
        self, images: Sequence[str | Path], caption: str = "", **kwargs: Any
    ) -> dict[str, Any]:
        return await self._run_in_sync_bridge("photo_upload", images, caption, **kwargs)

    async def delete_video(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("delete_video", aweme_id, check=check)
        return await self.services.interact.delete_video(aweme_id, check=check)

    async def visibility(
        self, aweme_id: str, *, visibility: int, check: bool = False
    ) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("visibility", aweme_id, visibility=visibility, check=check)
        return await self.services.interact.visibility(aweme_id, visibility=visibility, check=check)

    async def direct_relations(self, **kwargs: Any) -> dict[str, Any]:
        if self._sync_adapter is not None:
            return await self._call_adapter("direct_relations", **kwargs)
        return await self.services.direct.relations(**kwargs)

    async def direct_inbox_raw(
        self, protobuf_body: bytes, *, im_host: str | None = None
    ) -> bytes:
        if self._sync_adapter is not None:
            return await self._call_adapter("direct_inbox_raw", protobuf_body, im_host=im_host)
        return await self.services.direct.inbox_raw(protobuf_body, im_host=im_host)

    async def direct_inbox(self, **kwargs: Any) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter("direct_inbox", **kwargs)
        return await self.services.direct.inbox(**kwargs)

    async def direct_conversations(self, **kwargs: Any) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter("direct_conversations", **kwargs)
        return await self.services.direct.conversations(**kwargs)

    async def direct_conversation_info(
        self, conversation_id: str, *, conversation_short_id: int, **kwargs: Any
    ) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "direct_conversation_info",
                conversation_id,
                conversation_short_id=conversation_short_id,
                **kwargs,
            )
        return await self.services.direct.conversation_info(
            conversation_id, conversation_short_id=conversation_short_id, **kwargs
        )

    async def direct_create_conversation(
        self, participants: list[int], **kwargs: Any
    ) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "direct_create_conversation", participants, **kwargs
            )
        return await self.services.direct.create_conversation(participants, **kwargs)

    async def direct_messages(
        self, conversation_id: str, *, conversation_short_id: int, **kwargs: Any
    ) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "direct_messages",
                conversation_id,
                conversation_short_id=conversation_short_id,
                **kwargs,
            )
        return await self.services.direct.messages(
            conversation_id, conversation_short_id=conversation_short_id, **kwargs
        )

    async def direct_send(
        self, conversation_id: str, text: str, *, conversation_short_id: int, **kwargs: Any
    ) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "direct_send",
                conversation_id,
                text,
                conversation_short_id=conversation_short_id,
                **kwargs,
            )
        return await self.services.direct.send(
            conversation_id, text, conversation_short_id=conversation_short_id, **kwargs
        )

    async def direct_share(
        self, conversation_id: str, post: str | Video, *, conversation_short_id: int, **kwargs: Any
    ) -> IMResponse:
        """Send a TikTok post (a link, an ID, or a `Video`) as a direct message."""
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "direct_share",
                conversation_id,
                post,
                conversation_short_id=conversation_short_id,
                **kwargs,
            )
        return await self.services.direct.share_post(
            conversation_id,
            post if isinstance(post, Video) else await self.video_info(post),
            conversation_short_id=conversation_short_id,
            **kwargs,
        )

    async def direct_send_photo(
        self, conversation_id: str, photo: str | Path, **kwargs: Any
    ) -> IMResponse:
        """Send a picture (PNG, JPEG, or WebP) as a direct message."""
        return await self._run_in_sync_bridge("direct_send_photo", conversation_id, photo, **kwargs)

    def stream_direct_events(self, **kwargs: Any) -> AsyncIterator[DirectEvent]:
        """Yield direct messages as they happen. Same options as `Client.stream_direct_events`."""
        if self._sync_adapter is not None:
            return self._iter_adapter("stream_direct_events", **kwargs)
        return self.services.direct.stream_events(**kwargs)

    def direct_listener(self, **options: Any) -> AsyncDirectListener:
        """Handle direct messages with plain or `async` functions, then `await listener.run()`."""
        return AsyncDirectListener(self, **options)

    async def direct_mark_read(
        self, conversation_id: str, *, conversation_short_id: int, **kwargs: Any
    ) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "direct_mark_read",
                conversation_id,
                conversation_short_id=conversation_short_id,
                **kwargs,
            )
        return await self.services.direct.mark_read(
            conversation_id, conversation_short_id=conversation_short_id, **kwargs
        )

    async def direct_delete_conversation(
        self, conversation_id: str, *, conversation_short_id: int, **kwargs: Any
    ) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "direct_delete_conversation",
                conversation_id,
                conversation_short_id=conversation_short_id,
                **kwargs,
            )
        return await self.services.direct.delete_conversation(
            conversation_id, conversation_short_id=conversation_short_id, **kwargs
        )

    async def direct_delete_message(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        message_id: int,
        **kwargs: Any,
    ) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "direct_delete_message",
                conversation_id,
                conversation_short_id=conversation_short_id,
                message_id=message_id,
                **kwargs,
            )
        return await self.services.direct.delete_message(
            conversation_id,
            conversation_short_id=conversation_short_id,
            message_id=message_id,
            **kwargs,
        )

    async def direct_recall_message(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        server_message_id: int,
        **kwargs: Any,
    ) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "direct_recall_message",
                conversation_id,
                conversation_short_id=conversation_short_id,
                server_message_id=server_message_id,
                **kwargs,
            )
        return await self.services.direct.recall_message(
            conversation_id,
            conversation_short_id=conversation_short_id,
            server_message_id=server_message_id,
            **kwargs,
        )

    async def direct_react(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        server_message_id: int,
        key: str,
        **kwargs: Any,
    ) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "direct_react",
                conversation_id,
                conversation_short_id=conversation_short_id,
                server_message_id=server_message_id,
                key=key,
                **kwargs,
            )
        return await self.services.direct.react(
            conversation_id,
            conversation_short_id=conversation_short_id,
            server_message_id=server_message_id,
            key=key,
            **kwargs,
        )

    async def direct_typing(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        typing: bool = True,
        **kwargs: Any,
    ) -> IMResponse:
        if self._sync_adapter is not None:
            return await self._call_adapter(
                "direct_typing",
                conversation_id,
                conversation_short_id=conversation_short_id,
                typing=typing,
                **kwargs,
            )
        return await self.services.direct.typing(
            conversation_id,
            conversation_short_id=conversation_short_id,
            typing=typing,
            **kwargs,
        )

    # --- Cleanup & Context Manager ----------------------------------------------------------

    async def close(self) -> None:
        if self._sync_adapter is not None:
            async with self._get_lock():
                await asyncio.to_thread(self._sync_adapter.close)
            return
        for plugin in list(self._plugins):
            self.detach(plugin)
        await self.http.aclose()
        if self._owns_signer:
            await asyncio.to_thread(self.signer.close)

    async def __aenter__(self) -> AsyncClient:
        if self._needs_warmup:
            await self._warmup()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()
