"""tiktokrapi — modern TikTok web API client."""
from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import config, exceptions
from ._browser import app_language, page_details
from ._direct_engine import DirectEvent
from ._live_engine import LiveReconnect
from .async_http import AsyncHttpClient
from .auth.cdp import harvest_cdp_settings
from .auth.http_login import IDVChallenge, QRLoginSession
from .auth.ticketguard import TicketGuard
from .cache import TTLCache
from .endpoints import RequestSpec
from .http import HttpClient
from .im_proto import (
    ConversationCoreInfo,
    ConversationInfo,
    ConversationListPage,
    ConversationMessagesPage,
    CreateConversationResult,
    DirectMessage,
    IMResponse,
    ModifyPropertyResult,
    RecallMessageResult,
    SendMessageResult,
)
from .live import AsyncDirectListener, AsyncLiveListener, DirectListener, LiveListener
from .mixins.account import AccountMixin
from .mixins.analytics import AnalyticsMixin
from .mixins.auth import AuthMixin
from .mixins.comment import CommentMixin
from .mixins.direct import DirectMixin
from .mixins.effect import EffectMixin
from .mixins.feed import FeedMixin
from .mixins.hashtag import HashtagMixin
from .mixins.interact import InteractMixin, check_action_response
from .mixins.live import LiveMixin
from .mixins.music import MusicMixin
from .mixins.search import SearchMixin
from .mixins.upload import UploadMixin, extract_caption_tags
from .mixins.user import UserMixin
from .pacing import DEFAULT_LIMITS, ActionLimits, ActionPacer, saved_history
from .plugins import (
    DebugRecorderPlugin,
    FileSessionStore,
    MemorySessionStore,
    Plugin,
    ProxyPool,
    RateLimiterPlugin,
    RequestContext,
    RequestRecord,
    SessionStore,
    SignerProtocol,
)
from .services import AsyncServiceRegistry, ServiceRegistry
from .settings import ActionHistory, ClientSettings, DeviceProfile
from .signer import HttpSigner, NodeSigner, PythonSigner, Signer
from .types import (
    AccountAnalytics,
    ActionResult,
    AnalyticsPoint,
    AnalyticsSeries,
    AnalyticsShare,
    Collection,
    Effect,
    ExploreCategory,
    HashtagDetail,
    LiveGift,
    LiveRoom,
    Page,
    Playlist,
    SearchSuggestion,
    VideoAnalytics,
)
from .utils import random_device_id
from .webcast_proto import (
    LiveEvent,
    WebcastChatEvent,
    WebcastCommonData,
    WebcastControlEvent,
    WebcastFetchResult,
    WebcastGiftEvent,
    WebcastLikeEvent,
    WebcastMemberEvent,
    WebcastPushFrame,
    WebcastRoomUserSeqEvent,
    WebcastSocialEvent,
    WebcastUser,
    decode_push_frame,
    decode_push_frame_payload,
    decode_webcast_fetch_result,
    encode_ack_frame,
    encode_heartbeat_frame,
    encode_push_frame,
)

__version__ = "0.1.2"

__all__ = [
    "ActionLimits",
    "ActionPacer",
    "AccountAnalytics",
    "ActionResult",
    "AnalyticsPoint",
    "AnalyticsSeries",
    "AnalyticsShare",
    "AsyncClient",
    "AsyncDirectListener",
    "AsyncLiveListener",
    "AsyncHttpClient",
    "AsyncServiceRegistry",
    "Client",
    "ClientSettings",
    "Collection",
    "ConversationCoreInfo",
    "ConversationInfo",
    "ConversationListPage",
    "ConversationMessagesPage",
    "CreateConversationResult",
    "DebugRecorderPlugin",
    "DeviceProfile",
    "DirectEvent",
    "DirectListener",
    "DirectMessage",
    "Effect",
    "ExploreCategory",
    "FileSessionStore",
    "HashtagDetail",
    "HttpSigner",
    "IDVChallenge",
    "IMResponse",
    "LiveEvent",
    "LiveGift",
    "LiveListener",
    "LiveReconnect",
    "LiveRoom",
    "MemorySessionStore",
    "ModifyPropertyResult",
    "NodeSigner",
    "Page",
    "Playlist",
    "Plugin",
    "ProxyPool",
    "PythonSigner",
    "QRLoginSession",
    "RateLimiterPlugin",
    "RecallMessageResult",
    "RequestContext",
    "RequestRecord",
    "RequestSpec",
    "SearchSuggestion",
    "SendMessageResult",
    "ServiceRegistry",
    "SessionStore",
    "SignerProtocol",
    "TTLCache",
    "TicketGuard",
    "VideoAnalytics",
    "WebcastChatEvent",
    "WebcastCommonData",
    "WebcastControlEvent",
    "WebcastFetchResult",
    "WebcastGiftEvent",
    "WebcastLikeEvent",
    "WebcastMemberEvent",
    "WebcastPushFrame",
    "WebcastRoomUserSeqEvent",
    "WebcastSocialEvent",
    "WebcastUser",
    "check_action_response",
    "config",
    "decode_push_frame",
    "decode_push_frame_payload",
    "decode_webcast_fetch_result",
    "encode_ack_frame",
    "encode_heartbeat_frame",
    "encode_push_frame",
    "exceptions",
    "extract_caption_tags",
]


def _atomic_write_session(path: Path, cookies: dict[str, str]) -> None:
    """Write legacy Cookie-Editor session.json atomically: temp file + rename."""
    tmp_fd, tmp_path = tempfile.mkstemp(prefix=".session_", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(tmp_fd, "w") as f:
            arr = [
                {"name": k, "value": v, "domain": ".tiktok.com", "path": "/"}
                for k, v in cookies.items()
            ]
            json.dump(arr, f, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


class Client(
    AuthMixin,
    UserMixin,
    FeedMixin,
    InteractMixin,
    CommentMixin,
    DirectMixin,
    SearchMixin,
    HashtagMixin,
    MusicMixin,
    EffectMixin,
    LiveMixin,
    UploadMixin,
    AnalyticsMixin,
    AccountMixin,
):
    """TikTok web client (instagrapi-style).

    Usage:
        cl = Client()  # anonymous reads work out of the box
        user = cl.user_detail(unique_id="khaby.lame")

        cl = Client.from_settings("settings.json")  # or Client.from_session("session.json")
        videos, cursor, has_more = cl.user_posts(user.sec_uid)
        cl.like(videos[0].id)
        cl.dump_settings("settings.json")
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
        handle_exception: Callable[[RequestContext, Exception], bool] | None = None,
        ua: str | None = None,
        node_path: str = "node",
        signer: SignerProtocol | None = None,
        store: SessionStore | None = None,
        plugins: list[Any] | None = None,
        session_path: Path | None = None,
        settings_path: Path | None = None,
        warmup: bool = True,
    ):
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
        self.proxy = proxy_pool.current if proxy_pool else (proxy if proxy is not None else base.proxy)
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
        self._plugins: list[Any] = []

        def on_change(updated_cookies: dict[str, str]) -> None:
            self.cookies = dict(updated_cookies)
            self._persist_state()

        self.http = HttpClient(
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
        self.services = ServiceRegistry.from_http(
            self.http,
            get_im_host=lambda: self.im_host,
            get_device_id=lambda: self.device_id,
            get_device=lambda: self.device,
            get_ua=lambda: self.ua,
        )
        self._sec_uid_cache = self.services.users.sec_uid_cache
        self._uid_cache = self.services.users.uid_cache
        self._bind_request_defaults()

        for plugin in plugins or []:
            self.use(plugin)

        if warmup:
            self._warmup()

    def _saved_actions(self) -> ActionHistory | None:
        """What other scripts using the same login have done since."""
        return saved_history(self.store.load(), self.http.cookies) if self.store is not None else None

    def _persist_state(self, *, merge: bool = True) -> None:
        if merge:
            self.actions.sync()
        if self.store is not None:
            self.store.save(ClientSettings.model_validate(self.get_settings()))
        elif self.settings_path:
            self.dump_settings(self.settings_path)
        elif self.session_path:
            _atomic_write_session(self.session_path, self.cookies)

    def use(self, plugin: Any) -> Client:
        """Attach a plugin (`before_request`, `after_response`, `on_error`, `on_attach`)."""
        if plugin not in self._plugins:
            self._plugins.append(plugin)
            self.http.attach_plugin(plugin)
            fn = getattr(plugin, "on_attach", None)
            if callable(fn):
                fn(self)
        return self

    def detach(self, plugin: Any) -> Client:
        """Detach a previously attached plugin cleanly."""
        if plugin in self._plugins:
            self._plugins.remove(plugin)
            self.http.detach_plugin(plugin)
            fn = getattr(plugin, "on_detach", None)
            if callable(fn):
                fn(self)
        return self

    def set_signer(self, signer: SignerProtocol, *, close_previous: bool = True) -> None:
        """Hot-swap the URL/body signer at runtime."""
        prev = self.signer
        prev_owned = self._owns_signer
        self.signer = signer
        self._owns_signer = False
        self.http.signer = signer
        if close_previous and prev_owned and prev is not signer:
            prev.close()

    def set_store(self, store: SessionStore | None) -> None:
        """Attach or detach a pluggable `SessionStore` (pass None to detach)."""
        self.store = store

    def set_proxy_pool(self, pool: ProxyPool | None) -> None:
        """Attach or detach a `ProxyPool` for automatic proxy rotation."""
        self.proxy_pool = pool
        self.proxy = pool.current if pool else None
        self.http.set_proxy_pool(pool)

    def _warmup(self) -> None:
        """Hit /foryou HTML page — refreshes ttwid/csrf and mints a fresh msToken if returned.
        Clears stale persisted msToken if /foryou did not rotate it."""
        old_ms = self.http.ms_token
        try:
            r = self.http.raw_request(
                "GET",
                f"{config.API_BASE}/foryou",
                headers={"User-Agent": self.ua, "Accept": "text/html,application/xhtml+xml"},
                timeout=config.DEFAULT_TIMEOUT,
                ingest_cookies=False,
                retry_transient=False,
            )
            rotated = self.http._ingest_set_cookie(r)
            if old_ms and not rotated:
                self.http._clear_ms_token()
                self.cookies.pop("msToken", None)
            self._learn_from_page(r.text)
        except Exception:
            pass  # warmup is best-effort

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

    def _bind_request_defaults(self) -> None:
        orig = self.http.request

        def wrapped(path: str, **kwargs):
            kwargs.setdefault("device_id", self.device_id)
            kwargs.setdefault("verify_fp", self.verify_fp)
            if self.odin_id:
                kwargs.setdefault("odin_id", self.odin_id)
            return orig(path, **kwargs)

        self.http.request = wrapped  # type: ignore[method-assign]

    def set_proxy(self, proxy: str | None) -> None:
        """Set or clear HTTP(S) proxy for subsequent requests."""
        self.proxy = proxy
        self.http.set_proxy(proxy)

    def set_device(self, device: DeviceProfile) -> None:
        """Switch per-client device fingerprint (UA, OS, platform, screen)."""
        self.http.use_device(device)
        self.device, self.ua = self.http.device, self.http.ua
        self.signer.ua = self.ua

    def set_locale(
        self,
        language: str,
        *,
        region: str | None = None,
        tz_name: str | None = None,
    ) -> None:
        """Update language, region, and timezone on this client instance."""
        self.device.browser_language = language
        self.device.app_language = self.device.webcast_language = app_language(language)
        if region is not None:
            self.device.region = region
            self.device.priority_region = region
        if tz_name is not None:
            self.device.tz_name = tz_name

    @classmethod
    def from_cdp(
        cls,
        cdp_url: str = "http://127.0.0.1:9222",
        *,
        save_settings: str | Path | None = None,
        proxy: str | None = None,
        delay_range: tuple[float, float] | None = None,
        action_limits: ActionLimits | None = DEFAULT_LIMITS,
        node_path: str = "node",
        require_sessionid: bool = True,
        warmup: bool = False,
    ) -> Client:
        """Harvest cookies + matching UA from a running Brave/Chrome CDP session.

        Optionally persists the harvested session to `save_settings` (settings.json)
        so future runs can use `Client.from_settings(...)` with no browser running.
        """
        settings = harvest_cdp_settings(cdp_url, require_sessionid=require_sessionid)
        settings_path = Path(save_settings) if save_settings else None
        if settings_path:
            settings.dump(settings_path)
        return cls(
            settings=settings,
            proxy=proxy,
            delay_range=delay_range,
            action_limits=action_limits,
            node_path=node_path,
            settings_path=settings_path,
            warmup=warmup,
        )

    @classmethod
    def from_settings(
        cls,
        path: str | Path,
        *,
        proxy: str | None = None,
        delay_range: tuple[float, float] | None = None,
        action_limits: ActionLimits | None = DEFAULT_LIMITS,
        node_path: str = "node",
        persist: bool = True,
        warmup: bool = True,
    ) -> Client:
        """Load a full instagrapi-style settings.json (or Cookie-Editor session.json)."""
        p = Path(path)
        settings = ClientSettings.load(p)
        return cls(
            settings=settings,
            proxy=proxy,
            delay_range=delay_range,
            action_limits=action_limits,
            node_path=node_path,
            settings_path=p if persist else None,
            warmup=warmup,
        )

    @classmethod
    def from_session(
        cls,
        path: str | Path,
        *,
        device: DeviceProfile | None = None,
        device_id: str | None = None,
        verify_fp: str | None = None,
        odin_id: str | None = None,
        proxy: str | None = None,
        delay_range: tuple[float, float] | None = None,
        action_limits: ActionLimits | None = DEFAULT_LIMITS,
        node_path: str = "node",
        persist: bool = True,
        ua: str | None = None,
        warmup: bool = True,
    ) -> Client:
        """Load session from Cookie-Editor JSON or settings.json."""
        p = Path(path)
        settings = ClientSettings.load(p)
        raw = json.loads(p.read_text())
        is_settings_file = isinstance(raw, dict) and (
            "device" in raw or "device_id" in raw or "version" in raw
        )
        return cls(
            settings=settings,
            device=device,
            device_id=device_id,
            verify_fp=verify_fp,
            odin_id=odin_id,
            proxy=proxy,
            delay_range=delay_range,
            action_limits=action_limits,
            ua=ua,
            node_path=node_path,
            settings_path=p if (persist and is_settings_file) else None,
            session_path=p if (persist and not is_settings_file) else None,
            warmup=warmup,
        )

    def close(self) -> None:
        for plugin in list(self._plugins):
            self.detach(plugin)
        self.http.close()
        if self._owns_signer:
            self.signer.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


from .async_client import AsyncClient  # noqa: E402
