"""TikTok API error hierarchy."""
from __future__ import annotations

from datetime import datetime
from typing import Any


class TikTokError(Exception):
    """Base class for all tiktokrapi errors."""


class AuthError(TikTokError):
    """Session invalid, expired, or missing required cookies."""


class LoginRequired(AuthError):
    """TikTok only answers this request to a logged-in user. This can depend on the country."""


class SignatureError(TikTokError):
    """Server rejected signed URL — likely stale signer or bad payload."""


class RateLimited(TikTokError):
    """TikTok rate-limited this account / IP."""


class ActionBlocked(TikTokError):
    """TikTok accepted the HTTP call (200) but rejected the write action with non-zero status_code."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        status_msg: str = "",
        raw: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.status_msg = status_msg
        self.raw = dict(raw) if raw else {}


class ActionPaused(TikTokError):
    """The library held an action back, to protect the account. Nothing was sent.

    `reason` is empty when a limit was reached, and says what TikTok did when it gave a warning.
    """

    def __init__(self, message: str, *, until: datetime, reason: str = ""):
        super().__init__(message)
        self.until = until
        self.reason = reason


class NetworkError(TikTokError):
    """Transient transport, TLS, or proxy error after retries were exhausted."""


class LiveDisconnected(NetworkError):
    """The connection to a LIVE stream was lost and could not be restored."""


class MessagesDisconnected(NetworkError):
    """The connection that delivers new direct messages was lost and could not be restored."""


class NotFound(TikTokError):
    """Requested resource (user, video, comment) does not exist."""


class NotLive(NotFound):
    """The user or room is not LIVE right now."""


class PrivateAccount(TikTokError):
    """Account is private and the session has no access."""


class CaptchaRequired(TikTokError):
    """TikTok demanded a captcha — must be solved manually or via solver."""


class LoginError(TikTokError):
    """Login flow failed. `code` and `surface_message` capture what TikTok said."""

    def __init__(self, message: str, *, code: str = "", surface_message: str = ""):
        super().__init__(message)
        self.code = code
        self.surface_message = surface_message


class LoginRateLimited(LoginError):
    """TikTok said 'Maximum number of attempts'. Wait + try later (typically 1-24h)."""


class WrongCredentials(LoginError):
    """Username/password mismatch."""


class AccountLocked(LoginError):
    """Account locked, suspended, or under review."""


class CaptchaSolverError(LoginError):
    """Captcha encountered but solver failed/missing."""


class OTPError(LoginError):
    """OTP screen shown but no poller / poller failed."""


class SignerError(TikTokError):
    """Request signer failed (closed signer, remote HTTP error, or optional NodeSigner failure)."""


class UploadError(TikTokError):
    """Upload pipeline failed at some step."""


class InvalidResponse(TikTokError):
    """Server returned non-JSON or malformed response."""
