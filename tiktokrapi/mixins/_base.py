"""Shared Sans-I/O execution helper and static-typing host declaration for Client mixins."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..endpoints import RequestSpec

if TYPE_CHECKING:
    from ..auth.ticketguard import TicketGuard
    from ..http import HttpClient
    from ..plugins import SignerProtocol
    from ..settings import ClientSettings, DeviceProfile
    from ..types import Music, User, Video


def exec_spec(http: Any, spec: RequestSpec) -> dict[str, Any]:
    """Execute a Sans-I/O `RequestSpec` on either a real `HttpClient` or a minimal test stub."""
    execute = getattr(http, "execute", None)
    if callable(execute):
        return execute(spec)
    kwargs: dict[str, Any] = {
        "params": spec.params,
        "from_page": spec.from_page,
    }
    if spec.method != "GET":
        kwargs["method"] = spec.method
    if spec.referer is not None:
        kwargs["referer"] = spec.referer
    if not spec.sign:
        kwargs["sign"] = False
    if spec.body is not None:
        kwargs["body"] = spec.body
    return http.request(spec.path, **kwargs)


class _ClientMixinBase:
    """Empty runtime base class providing static type visibility for shared `Client` attributes."""

    if TYPE_CHECKING:
        http: HttpClient
        device: DeviceProfile
        ua: str
        device_id: str
        verify_fp: str
        odin_id: str
        im_host: str
        proxy: str | None
        delay_range: tuple[float, float] | None
        cookies: dict[str, str]
        signer: SignerProtocol
        ticket_guard: TicketGuard

        def _warmup(self) -> None: ...
        def _persist_state(self) -> None: ...
        def set_device(self, device: DeviceProfile) -> None: ...
        def set_settings(self, settings: dict[str, Any] | ClientSettings) -> ClientSettings: ...
        def account_info(self) -> dict[str, Any]: ...
        def user_detail(
            self, *, unique_id: str | None = None, sec_uid: str | None = None
        ) -> User: ...
        def resolve_video_id(self, video_id_or_url: str) -> str: ...
        def video_info(self, video_id_or_url: str) -> Video: ...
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
