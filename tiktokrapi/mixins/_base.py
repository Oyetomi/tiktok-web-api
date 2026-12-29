"""Shared service delegation and static-typing host declaration for Client mixins."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..services._common import exec_spec

__all__ = ["_ClientMixinBase", "exec_spec"]

if TYPE_CHECKING:
    from ..auth.ticketguard import TicketGuard
    from ..http import HttpClient
    from ..im_proto import MediaUploadConfig
    from ..pacing import ActionPacer
    from ..plugins import SignerProtocol
    from ..services.sync import ServiceRegistry
    from ..settings import ClientSettings, DeviceProfile
    from ..types import Music, User, Video


class _ClientMixinBase:
    """Shared base providing lazy `ServiceRegistry` lookup and static type visibility for `Client` mixins."""

    if TYPE_CHECKING:
        http: HttpClient
        services: ServiceRegistry
        device: DeviceProfile
        ua: str
        device_id: str
        verify_fp: str
        odin_id: str
        im_host: str
        proxy: str | None
        delay_range: tuple[float, float] | None
        actions: ActionPacer
        cookies: dict[str, str]
        signer: SignerProtocol
        ticket_guard: TicketGuard

        def _warmup(self) -> None: ...
        def _persist_state(self, *, merge: bool = True) -> None: ...
        def set_device(self, device: DeviceProfile) -> None: ...
        def set_settings(self, settings: dict[str, Any] | ClientSettings) -> ClientSettings: ...
        def account_info(self) -> dict[str, Any]: ...
        def user_detail(
            self, *, unique_id: str | None = None, sec_uid: str | None = None
        ) -> User: ...
        def resolve_video_id(self, video_id_or_url: str) -> str: ...
        def video_info(self, video_id_or_url: str) -> Video: ...
        def _store_message_photo(self, data: bytes, place: MediaUploadConfig) -> tuple[str, str]: ...
        def music_info(self, music_id: str, *, language: str = "en") -> Music: ...
        def music_download(
            self,
            music_id: str,
            folder: Any = ".",
            *,
            filename: str | None = None,
            music: Music | None = None,
            overwrite: bool = True,
            progress_callback: Any = None,
        ) -> Any: ...

    def _services(self) -> ServiceRegistry:
        """Return `self.services` on `Client`, or lazily build one for standalone mixin subclasses."""
        svc: ServiceRegistry | None = getattr(self, "services", None)
        if svc is not None:
            return svc
        svc = getattr(self, "_lazy_services", None)
        if svc is None:
            from ..services.sync import ServiceRegistry
            from .feed import FeedMixin
            from .user import UserMixin

            cls = type(self)
            resolve_vid = (
                self.resolve_video_id
                if callable(getattr(self, "resolve_video_id", None))
                and getattr(cls, "resolve_video_id", None) is not FeedMixin.resolve_video_id
                else None
            )
            get_user_detail = (
                self.user_detail
                if callable(getattr(self, "user_detail", None))
                and getattr(cls, "user_detail", None) is not UserMixin.user_detail
                else None
            )
            get_video_info = (
                self.video_info
                if callable(getattr(self, "video_info", None))
                and getattr(cls, "video_info", None) is not FeedMixin.video_info
                else None
            )
            svc = ServiceRegistry.from_http(
                self.http,
                get_im_host=lambda: getattr(self, "im_host", None) or "im-api-sg.tiktok.com",
                get_device_id=lambda: getattr(self, "device_id", None) or "",
                get_device=lambda: getattr(self, "device", None),
                get_ua=lambda: getattr(self, "ua", None),
                resolve_video_id=resolve_vid,
                get_user_detail=get_user_detail,
                get_video_info=get_video_info,
            )
            self._lazy_services = svc
        return svc
