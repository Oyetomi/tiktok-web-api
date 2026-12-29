"""Pure-HTTP TikTok passport login using TicketGuard (ECDSA P-256) + mix_mode=1 XOR cipher."""
from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from .. import config, exceptions
from .cipher import build_login_body, encode_credential

if TYPE_CHECKING:
    from .. import Client
    from .imap_otp import IMAPOTPPoller

REGION_HASH_SALT = "aDy0TUhtql92P7hScCs97YWMT-jub2q9"
PASSPORT_AID = 1459
LOGIN_PAGE_URL = f"{config.API_BASE}/login/phone-or-email/email"
REGION_HOSTS = (
    "https://login-us.www.tiktok.com",
    "https://login-eu.www.tiktok.com",
)

# Verified from TikTok login bundle 8102.88ddc5ab.js
IDV_CHANNEL_TYPES: dict[int, str] = {
    1: "mobile",
    2: "email",
    3: "password",
    4: "mobile",
    5: "email",
    7: "passkey",
    8: "trusted_friend",
    9: "security_question",
    14: "totp",
}


@dataclass(frozen=True)
class IDVChannel:
    type_id: int
    kind: str
    info: str
    pseudo_id: str = ""
    is_default: bool = False


@dataclass(frozen=True)
class IDVChallenge:
    """Parsed `x-tt-verify-idv-decision-conf` payload from a 2135 login challenge."""

    passport_ticket: str
    channels: tuple[IDVChannel, ...]
    domain: str
    raw: dict[str, Any]


def parse_idv_challenge(raw_header: str, *, domain: str = "") -> IDVChallenge | None:
    try:
        conf = json.loads(raw_header)
    except Exception:
        return None
    if not isinstance(conf, dict):
        return None
    channels: list[IDVChannel] = []
    for item in conf.get("extra") or []:
        if not isinstance(item, dict):
            continue
        t_id = int(item.get("type") or 0)
        channels.append(
            IDVChannel(
                type_id=t_id,
                kind=IDV_CHANNEL_TYPES.get(t_id, f"type_{t_id}"),
                info=str(item.get("info") or ""),
                pseudo_id=str(item.get("pseudo_id") or ""),
                is_default=bool(item.get("is_default", False)),
            )
        )
    return IDVChallenge(
        passport_ticket=str(conf.get("passport_ticket") or ""),
        channels=tuple(channels),
        domain=domain,
        raw=conf,
    )


def _identifier_type_and_field(identifier: str) -> tuple[int, str, str]:
    """Return (region_type_enum, login_body_field, normalized_identifier).
    Enum values verified from TikTok login bundle 3191.91609732.js:
      Mobile=1, Email=2, Username=3.
    """
    s = identifier.strip()
    if "@" in s:
        return 2, "email", s
    if s.startswith("+") or s.isdigit():
        return 1, "mobile", s
    return 3, "username", s.lower()


def hash_region_identifier(identifier: str) -> str:
    return hashlib.sha256((identifier + REGION_HASH_SALT).encode("utf-8")).hexdigest()


def discover_passport_region(
    client: Client,
    identifier: str,
    *,
    region_type: int,
) -> str:
    """Query TikTok's passport region service to find the account's regional login host."""
    path = "/passport/web/region/"
    hashed_id = hash_region_identifier(identifier)
    csrf = (
        client.http.cookies.get("passport_csrf_token")
        or client.http.cookies.get("tt_csrf_token")
        or ""
    )
    body = urlencode({
        "hashed_id": hashed_id,
        "type": str(region_type),
        "aid": str(PASSPORT_AID),
    })

    for host in REGION_HOSTS:
        try:
            url = client.signer.sign(
                f"{host}{path}?aid={PASSPORT_AID}&device_id={client.device_id}"
            )
            headers = {
                "User-Agent": client.ua,
                "Referer": LOGIN_PAGE_URL,
                "Origin": config.API_BASE,
                "Content-Type": "application/x-www-form-urlencoded",
                "x-tt-passport-csrf-token": csrf,
                **client.ticket_guard.sign_headers(path),
            }
            r = client.http.session.post(
                url, data=body, headers=headers, timeout=config.DEFAULT_TIMEOUT
            )
            client.http._ingest_set_cookie(r)
            client.ticket_guard.ingest_response_headers(r.headers)
            if r.status_code == 200 and r.text.startswith("{"):
                payload = r.json()
                domain = (payload.get("data") or {}).get("domain")
                if isinstance(domain, str) and domain:
                    return domain
        except Exception:
            continue
    return "www.tiktok.com"


def _classify_passport_error(
    error_code: str,
    description: str,
    headers: dict[str, str],
    *,
    domain: str = "",
) -> exceptions.TikTokError:
    lower = description.lower()

    # Check IDV / email or SMS 2FA decision header
    idv_raw = next(
        (v for k, v in headers.items() if k.lower() == "x-tt-verify-idv-decision-conf" and v),
        None,
    )
    if idv_raw or error_code == "2135":
        challenge = parse_idv_challenge(idv_raw, domain=domain) if idv_raw else None
        channels = ""
        if challenge and challenge.channels:
            infos = [f"{ch.kind}:{ch.info}" for ch in challenge.channels if ch.info]
            if infos:
                channels = f" ({', '.join(infos)})"
        err = exceptions.OTPError(
            f"TikTok requires identity verification / 2FA{channels}: {description or 'IDV required'}",
            code=error_code or "2135",
            surface_message=idv_raw or description,
        )
        err.challenge = challenge  # type: ignore[attr-defined]
        return err

    if "captcha" in lower or "verify" in lower or error_code == "1105":
        return exceptions.CaptchaRequired(
            f"TikTok login requires CAPTCHA (code={error_code}): {description}"
        )
    if any(k in lower for k in ("maximum number", "too many attempts", "try again later")):
        return exceptions.LoginRateLimited(
            f"TikTok login rate limited (code={error_code}): {description}",
            code=error_code,
            surface_message=description,
        )
    if any(k in lower for k in ("incorrect", "wrong password", "doesn't exist", "not exist")):
        return exceptions.WrongCredentials(
            f"Wrong credentials (code={error_code}): {description}",
            code=error_code,
            surface_message=description,
        )
    if any(k in lower for k in ("suspended", "locked", "under review", "banned")):
        return exceptions.AccountLocked(
            f"Account locked (code={error_code}): {description}",
            code=error_code,
            surface_message=description,
        )
    return exceptions.LoginError(
        f"TikTok login failed (code={error_code}): {description}",
        code=error_code,
        surface_message=description,
    )


def _passport_post(
    client: Client,
    domain: str,
    path: str,
    body_params: dict[str, str],
    *,
    query_extra: dict[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, str], int]:
    """Signed POST against TikTok's passport host with TicketGuard + X-Gnarly(body)."""
    body = urlencode(body_params)
    query_params: dict[str, str] = {
        "aid": str(PASSPORT_AID),
        "account_sdk_source": "web",
        "device_id": client.device_id,
        "region": client.device.region,
        "language": client.device.app_language.split("-")[0],
        "locale": client.device.app_language,
    }
    if client.http.ms_token:
        query_params["msToken"] = client.http.ms_token
    if query_extra:
        query_params.update(query_extra)

    url = client.signer.sign(f"https://{domain}{path}?{urlencode(query_params)}", body=body)
    csrf = (
        client.http.cookies.get("passport_csrf_token")
        or client.http.cookies.get("tt_csrf_token")
        or ""
    )
    headers = {
        "User-Agent": client.ua,
        "Referer": LOGIN_PAGE_URL,
        "Origin": config.API_BASE,
        "Content-Type": "application/x-www-form-urlencoded",
        "x-tt-passport-csrf-token": csrf,
        **client.ticket_guard.sign_headers(path),
    }
    resp = client.http.session.post(
        url, data=body, headers=headers, timeout=config.DEFAULT_TIMEOUT
    )
    client.http._ingest_set_cookie(resp)
    client.cookies = dict(client.http.cookies)
    client.ticket_guard.ingest_response_headers(resp.headers)

    if not resp.text.startswith("{"):
        raise exceptions.InvalidResponse(
            f"passport {path} returned non-JSON (status {resp.status_code}): {resp.text[:200]}"
        )
    return resp.json(), dict(resp.headers), resp.status_code


def send_email_2fa_code(
    client: Client,
    verify_ticket: str,
    *,
    domain: str = "www.tiktok.com",
    code_type: int = 24,
    email_theme: int = 2,
) -> dict[str, Any]:
    """Trigger TikTok to email a 6-digit 2FA verification code.

    Endpoint & parameters (`type=24`, `email_theme=2`) verified from `tiktok-48-4-2.apk`
    (`TwoStepAuthApi.sendEmailCode` / `X.C48491FxM`).
    """
    payload, _, _ = _passport_post(
        client,
        domain,
        "/passport/email/send_code/",
        {
            "verify_ticket": verify_ticket,
            "type": str(code_type),
            "email_theme": str(email_theme),
        },
    )
    data = payload.get("data") or {}
    if payload.get("message") != "success" and data.get("error_code"):
        raise exceptions.OTPError(
            f"send_email_2fa_code failed (code={data.get('error_code')}): {data.get('description')}",
            code=str(data.get("error_code")),
            surface_message=str(data.get("description") or ""),
        )
    return data


def verify_email_2fa_code(
    client: Client,
    verify_ticket: str,
    code: str,
    *,
    domain: str = "www.tiktok.com",
    email: str = "",
    code_type: int = 24,
) -> str:
    """Verify a 6-digit email 2FA code and return the verified ticket.

    Verified from `tiktok-48-4-2.apk` (`TwoStepAuthApi.verifyEmailCode` / `X.C48491FxM`):
    `mix_mode=1` XOR-0x05 encodes `email`, `code`, AND `type` (e.g. "24" -> "3731").
    """
    params = {
        "mix_mode": "1",
        "code": encode_credential(code.strip()),
        "type": encode_credential(str(code_type)),
        "verify_ticket": verify_ticket,
    }
    if email:
        params["email"] = encode_credential(email.strip())

    payload, _, _ = _passport_post(client, domain, "/passport/email/check_code/", params)
    data = payload.get("data") or {}
    if payload.get("message") != "success" and data.get("error_code"):
        raise exceptions.OTPError(
            f"verify_email_2fa_code failed (code={data.get('error_code')}): {data.get('description')}",
            code=str(data.get("error_code")),
            surface_message=str(data.get("description") or ""),
        )
    return str(data.get("ticket") or verify_ticket)


def verify_totp_2fa_code(
    client: Client,
    verify_ticket: str,
    code: str,
    *,
    domain: str = "www.tiktok.com",
) -> str:
    """Verify a 6-digit TOTP authenticator code (`TwoStepAuthApi.verifyTotpWithoutLogin`)."""
    payload, _, _ = _passport_post(
        client,
        domain,
        "/passport/totp/verify_without_login/",
        {
            "aid": str(PASSPORT_AID),
            "code": code.strip(),
            "verify_ticket": verify_ticket,
        },
    )
    data = payload.get("data") or {}
    if payload.get("message") != "success" and data.get("error_code"):
        raise exceptions.OTPError(
            f"verify_totp_2fa_code failed (code={data.get('error_code')}): {data.get('description')}",
            code=str(data.get("error_code")),
            surface_message=str(data.get("description") or ""),
        )
    return str(data.get("ticket") or verify_ticket)


def http_login(
    client: Client,
    username: str,
    password: str,
    *,
    passport_ticket: str | None = None,
    challenge_handler: Callable[[IDVChallenge], str | None] | None = None,
    verification_code_handler: Callable[[IDVChallenge], str | None] | None = None,
    otp_poller: IMAPOTPPoller | None = None,
) -> dict[str, Any]:
    """Perform pure-HTTP login against TikTok's regional passport endpoint.

    Updates `client.cookies`, `client.http.cookies`, and `client.ticket_guard` in place.
    If TikTok returns an IDV 2FA challenge (`bd-tt-error-code: 2135`), resolves it via:
      1. `challenge_handler(challenge)` -> returns a ready `passport_ticket` to replay; OR
      2. `verification_code_handler(challenge)` -> sends email code, asks callback for 6-digit
         code, verifies via `/passport/email/check_code/`, and replays login; OR
      3. `otp_poller` (`IMAPOTPPoller`) -> sends email code, polls Gmail/IMAP automatically,
         verifies via `/passport/email/check_code/`, and replays login; OR
      4. raises `OTPError` with `.challenge` populated as an `IDVChallenge`.
    """
    region_type, field_name, normalized = _identifier_type_and_field(username)

    # 1. Warmup login page for initial csrf/ttwid cookies
    r0 = client.http.session.get(
        LOGIN_PAGE_URL,
        headers={"User-Agent": client.ua, "Accept": "text/html,application/xhtml+xml"},
        timeout=config.DEFAULT_TIMEOUT,
    )
    client.http._ingest_set_cookie(r0)

    # Set TicketGuard client_data cookie matching browser init
    tg_cookie = client.ticket_guard.client_data_cookie(scene="login")
    client.http.cookies["tt_ticket_guard_client_data"] = tg_cookie
    client.http.session.cookies.set(
        "tt_ticket_guard_client_data", tg_cookie, domain=".tiktok.com", path="/"
    )

    # 2. Discover regional passport domain
    domain = discover_passport_region(client, normalized, region_type=region_type)
    path = "/passport/web/user/login/"

    def _post_login(ticket: str | None) -> tuple[dict[str, Any], dict[str, str], int]:
        body = build_login_body(
            normalized,
            password,
            aid=PASSPORT_AID,
            region=client.device.region,
            language=client.device.app_language.split("-")[0],
            locale=client.device.app_language,
            device_id=client.device_id,
            field_name=field_name,
        )
        query_params: dict[str, str] = {
            "aid": str(PASSPORT_AID),
            "account_sdk_source": "web",
            "device_id": client.device_id,
            "region": client.device.region,
            "language": client.device.app_language.split("-")[0],
            "locale": client.device.app_language,
        }
        if client.http.ms_token:
            query_params["msToken"] = client.http.ms_token
        if ticket:
            query_params["passport_ticket"] = ticket
            query_params["replayFromIdv"] = "true"

        url = client.signer.sign(f"https://{domain}{path}?{urlencode(query_params)}", body=body)
        csrf = (
            client.http.cookies.get("passport_csrf_token")
            or client.http.cookies.get("tt_csrf_token")
            or ""
        )
        headers = {
            "User-Agent": client.ua,
            "Referer": LOGIN_PAGE_URL,
            "Origin": config.API_BASE,
            "Content-Type": "application/x-www-form-urlencoded",
            "x-tt-passport-csrf-token": csrf,
            **client.ticket_guard.sign_headers(path),
        }
        resp = client.http.session.post(
            url, data=body, headers=headers, timeout=config.DEFAULT_TIMEOUT
        )
        client.http._ingest_set_cookie(resp)
        client.cookies = dict(client.http.cookies)
        client.ticket_guard.ingest_response_headers(resp.headers)

        if not resp.text.startswith("{"):
            raise exceptions.InvalidResponse(
                f"passport login returned non-JSON (status {resp.status_code}): {resp.text[:200]}"
            )
        return resp.json(), dict(resp.headers), resp.status_code

    payload, resp_headers, _ = _post_login(passport_ticket)
    data = payload.get("data") or {}
    if payload.get("message") == "success" and not data.get("error_code"):
        if client.settings_path:
            client.dump_settings(client.settings_path)
        return data

    err_code = str(data.get("error_code") or resp_headers.get("bd-tt-error-code") or "")
    desc = str(data.get("description") or data.get("message") or payload.get("message") or "")
    err = _classify_passport_error(err_code, desc, resp_headers, domain=domain)

    # Automated or callback-driven IDV 2FA completion
    challenge: IDVChallenge | None = getattr(err, "challenge", None)
    if challenge is not None and not passport_ticket:
        verified_ticket: str | None = None
        if challenge_handler is not None:
            verified_ticket = challenge_handler(challenge)
        elif verification_code_handler is not None or otp_poller is not None:
            sent_ts = time.time()
            send_email_2fa_code(client, challenge.passport_ticket, domain=domain)
            code = (
                verification_code_handler(challenge)
                if verification_code_handler is not None
                else otp_poller.wait_for_code(timeout=120, since_ts=sent_ts)  # type: ignore[union-attr]
            )
            if code:
                verified_ticket = verify_email_2fa_code(
                    client,
                    challenge.passport_ticket,
                    code,
                    domain=domain,
                    email=normalized if field_name == "email" else "",
                )
        if verified_ticket:
            payload2, resp_headers2, _ = _post_login(verified_ticket)
            data2 = payload2.get("data") or {}
            if payload2.get("message") == "success" and not data2.get("error_code"):
                if client.settings_path:
                    client.dump_settings(client.settings_path)
                return data2
            err_code2 = str(data2.get("error_code") or resp_headers2.get("bd-tt-error-code") or "")
            desc2 = str(data2.get("description") or data2.get("message") or payload2.get("message") or "")
            raise _classify_passport_error(err_code2, desc2, resp_headers2, domain=domain)

    raise err
