"""Session & settings persistence mixin (instagrapi-style)."""
from __future__ import annotations

import contextlib
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from ..auth.browser_login import browser_login
from ..auth.http_login import (
    IDVChallenge,
    QRLoginSession,
    http_login,
    login_with_email_code,
    poll_qr_login,
    send_email_login_code,
    start_qr_login,
)
from ..auth.ticketguard import TicketGuard
from ..exceptions import LoginRateLimited
from ..pacing import saved_history
from ..settings import ClientSettings
from ..utils import dump_session, load_session
from ._base import _ClientMixinBase

if TYPE_CHECKING:
    from .. import Client
    from ..auth.imap_otp import IMAPOTPPoller


class AuthMixin(_ClientMixinBase):
    def login(
        self,
        username: str,
        password: str,
        *,
        method: Literal["auto", "http", "browser"] = "auto",
        passport_ticket: str | None = None,
        challenge_handler: Callable[[IDVChallenge], str | None] | None = None,
        verification_code_handler: Callable[[Any], str | None] | None = None,
        totp_code_handler: Callable[[IDVChallenge], str | None] | None = None,
        otp_poller: IMAPOTPPoller | None = None,
        headless: bool = False,
        browser_path: str | None = None,
        profile_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        """Log into TikTok and populate this Client's session cookies + settings.

        Modes:
          - `method="http"`: pure HTTP (`TicketGuard` + regional discovery + XOR cipher + 2FA).
          - `method="browser"`: zero-dependency real Chrome/Brave over CDP (runs `webmssdk.js` natively).
          - `method="auto"` (default): tries pure HTTP first; if TikTok returns a risk-block
            (`LoginRateLimited` / `code=7`), automatically falls back to real Chrome/Brave CDP.
        """
        if method in ("auto", "http"):
            try:
                return http_login(
                    cast("Client", self),
                    username,
                    password,
                    passport_ticket=passport_ticket,
                    challenge_handler=challenge_handler,
                    verification_code_handler=verification_code_handler,
                    totp_code_handler=totp_code_handler,
                    otp_poller=otp_poller,
                )
            except LoginRateLimited:
                if method == "http":
                    raise

        settings = browser_login(
            username,
            password,
            browser_path=browser_path,
            profile_dir=profile_dir,
            headless=headless,
            proxy=self.proxy,
            otp_poller=otp_poller,
            verification_code_handler=verification_code_handler,
        )
        self.set_settings(settings)
        self._persist_state()
        return {"cookies": len(settings.cookies), "sessionid_present": "sessionid" in settings.cookies}

    def login_by_sessionid(self, sessionid: str, *, verify: bool = True) -> dict[str, Any]:
        """Authenticate using a bare `sessionid` cookie string (instagrapi-style).

        Sets `sessionid` in the cookie jar, warms up `ttwid`/`tt_csrf_token`, and
        optionally verifies the session via `account_info()`.
        """
        sid = sessionid.strip()
        if not sid:
            raise ValueError("sessionid must be non-empty")
        self.cookies["sessionid"] = sid
        self.http.cookies["sessionid"] = sid
        self.http._sync_session_cookies(self.http.cookies)
        self._warmup()
        info = self.account_info() if verify else {}
        if verify and info.get("message") != "success":
            from .. import exceptions

            raise exceptions.AuthError(f"sessionid rejected by account_info: {info}")
        self._persist_state()
        return info

    def start_qr_login(self) -> QRLoginSession:
        """Start pure-HTTP QR login (returns `QRLoginSession` with PNG bytes and scan URL)."""
        return start_qr_login(cast("Client", self))

    def login_qr(
        self,
        *,
        save_qr_path: str | Path | None = None,
        on_qr: Callable[[QRLoginSession], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        timeout: float = 180.0,
    ) -> dict[str, Any]:
        """Pure-HTTP QR-code login (zero password cooldown, zero CAPTCHA, zero browser).

        Scan the generated QR code with the TikTok mobile app; once confirmed, cookies
        (`sessionid`, `sid_tt`, `msToken`) are loaded into this Client and persisted.
        """
        client = cast("Client", self)
        qr = start_qr_login(client)
        if save_qr_path:
            qr.save_png(save_qr_path)
        if on_qr:
            on_qr(qr)
        return poll_qr_login(client, qr, timeout=timeout, on_status=on_status)

    def login_email_code(
        self,
        email: str,
        *,
        code_handler: Callable[[str], str] | None = None,
        otp_poller: IMAPOTPPoller | None = None,
    ) -> dict[str, Any]:
        """Passwordless email-code login (`POST /passport/web/email/send_code/` + `code_login/`)."""
        import time

        client = cast("Client", self)
        sent_ts = time.time()
        domain, _ = send_email_login_code(client, email)
        if code_handler is not None:
            code = code_handler(email)
        elif otp_poller is not None:
            code = otp_poller.wait_for_code(timeout=120, since_ts=sent_ts)
        else:
            raise ValueError("Provide either code_handler or otp_poller for login_email_code")
        return login_with_email_code(client, email, code, domain=domain)

    def account_info(self) -> dict[str, Any]:
        """Fetch logged-in account details via `/passport/web/account/info/`."""
        return self._services().users.account_info()

    def is_session_valid(self) -> bool:
        """Verify live session validity against TikTok without raising on expired cookies."""
        if not self.http.is_logged_in:
            return False
        try:
            info = self.account_info()
            return info.get("message") == "success" and bool((info.get("data") or {}).get("user_id") or (info.get("data") or {}).get("sec_user_id"))
        except Exception:
            return False

    def get_settings(self) -> dict[str, Any]:
        """Return full serializable settings dict (cookies, device, IDs, proxy, delay, IM host, TicketGuard)."""
        tg = getattr(self, "ticket_guard", None)
        return ClientSettings(
            cookies=dict(self.http.cookies if hasattr(self, "http") and self.http else self.cookies),
            device=self.device.model_copy(),
            device_id=self.device_id,
            verify_fp=self.verify_fp,
            odin_id=self.odin_id,
            proxy=self.proxy,
            delay_range=self.delay_range,
            im_host=getattr(self, "im_host", "im-api-sg.tiktok.com"),
            ticket_guard_private_key_pem=tg.private_key_pem if tg else None,
            ticket_guard_ticket=tg.ticket if tg else "",
            ticket_guard_ts_sign=tg.ts_sign if tg else "",
            actions=self.actions.history,
        ).model_dump(mode="json")

    def set_settings(self, settings: dict[str, Any] | ClientSettings) -> ClientSettings:
        """Apply a settings dict or ClientSettings object to this live Client."""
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
        if hasattr(self, "http") and self.http is not None:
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
        """Atomically persist full client settings (cookies + device + IDs) to JSON."""
        if Path(path).exists():  # keep the history of an account that is logging in again
            with contextlib.suppress(OSError, ValueError):
                self.actions.merge(saved_history(ClientSettings.load(path), self.http.cookies))
        return ClientSettings.model_validate(self.get_settings()).dump(path)

    def load_settings(self, path: str | Path) -> ClientSettings:
        """Load settings.json (or legacy Cookie-Editor session.json) into this Client."""
        parsed = ClientSettings.load(path)
        return self.set_settings(parsed)

    def load_session(self, path: str | Path) -> None:
        """Load cookies from a Playwright/browser export or settings file."""
        cookies = load_session(path)
        self.cookies = cookies
        if hasattr(self, "http") and self.http is not None:
            self.http.cookies = cookies
            self.http.session.cookies.update(cookies)

    def dump_session(self, path: str | Path) -> None:
        dump_session(self.cookies, path)
