"""Pure-HTTP TikTok passport login using TicketGuard (ECDSA P-256) + mix_mode=1 XOR cipher."""
from __future__ import annotations

import base64
import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from .. import config, exceptions
from .cipher import build_login_body, encode_credential

if TYPE_CHECKING:
    from .. import Client
    from .imap_otp import IMAPOTPPoller

REGION_HASH_SALT = "aDy0TUhtql92P7hScCs97YWMT-jub2q9"
PASSPORT_AID = 1459
ACCOUNT_SDK_VERSION = '"1.0.19"'
LOGIN_PAGE_URL = f"{config.API_BASE}/login/phone-or-email/email"
PAGE = "text/html,application/xhtml+xml"
QR_LOGIN_REFERER = f"{config.API_BASE}/login/qrcode"
REGION_HOSTS = (
    "https://login-us.www.tiktok.com",
    "https://login-eu.www.tiktok.com",
)
QR_POLL_HOSTS = (
    "https://www.tiktok.com",
    "https://web-sg.tiktok.com",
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
                url, data=body, headers=client.http.browser_headers("POST", url, headers), timeout=config.DEFAULT_TIMEOUT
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


@dataclass(frozen=True)
class QRLoginSession:
    """Active pure-HTTP TikTok QR login challenge from `/passport/web/get_qrcode/`."""

    token: str
    qrcode_png: bytes
    qrcode_url: str
    expire_time: int
    app_name: str = ""
    ttwid_migration_ticket: str = ""

    def save_png(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.qrcode_png)
        return target


def _passport_csrf(client: Client) -> str:
    return (
        client.http.cookies.get("passport_csrf_token")
        or client.http.cookies.get("passport_csrf_token_default")
        or client.http.cookies.get("tt_csrf_token")
        or ""
    )


def _ensure_login_warmup(client: Client) -> None:
    """Warm up login page + TicketGuard cookie + msToken before passport calls."""
    r0 = client.http.session.get(
        LOGIN_PAGE_URL,
        headers=client.http.browser_headers("GET", LOGIN_PAGE_URL, {"Accept": PAGE}),
        timeout=config.DEFAULT_TIMEOUT,
    )
    client.http._ingest_set_cookie(r0)
    client._learn_from_page(r0.text)
    tg_cookie = client.ticket_guard.client_data_cookie(scene="login")
    client.http.cookies["tt_ticket_guard_client_data"] = tg_cookie
    client.http.session.cookies.set(
        "tt_ticket_guard_client_data", tg_cookie, domain=".tiktok.com", path="/"
    )


def _passport_common_query(client: Client, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Query params matching TikTok web account SDK (`4253.88c68e5f.js`)."""
    qp: dict[str, str] = {
        "aid": str(PASSPORT_AID),
        "account_sdk_source": "web",
        "sdk_version": ACCOUNT_SDK_VERSION,
        "unified_sdk": "1",
        "multi_login": "1",
        "device_id": client.device_id,
        "region": client.http.region,
        "language": client.device.app_language.split("-")[0],
        "locale": client.device.app_language,
    }
    if client.verify_fp:
        qp["verifyFp"] = client.verify_fp
    if client.http.ms_token:
        qp["msToken"] = client.http.ms_token
    if extra:
        qp.update(extra)
    return qp


def _passport_post(
    client: Client,
    domain: str,
    path: str,
    body_params: dict[str, str],
    *,
    query_extra: dict[str, str] | None = None,
    referer: str = LOGIN_PAGE_URL,
) -> tuple[dict[str, Any], dict[str, str], int]:
    """Signed POST against TikTok's passport host with TicketGuard + X-Gnarly(body)."""
    body = urlencode(body_params)
    query_params = _passport_common_query(client, query_extra)
    url = client.signer.sign(f"https://{domain}{path}?{urlencode(query_params)}", body=body)
    headers = {
        "User-Agent": client.ua,
        "Referer": referer,
        "Origin": config.API_BASE,
        "Accept": "application/json, text/javascript",
        "Content-Type": "application/x-www-form-urlencoded",
        "x-tt-passport-csrf-token": _passport_csrf(client),
        **client.ticket_guard.sign_headers(path),
    }
    resp = client.http.session.post(
        url, data=body, headers=client.http.browser_headers("POST", url, headers), timeout=config.DEFAULT_TIMEOUT
    )
    client.http._ingest_set_cookie(resp)
    client.cookies = dict(client.http.cookies)
    client.ticket_guard.ingest_response_headers(resp.headers)

    if not resp.text.startswith("{"):
        raise exceptions.InvalidResponse(
            f"passport {path} returned non-JSON (status {resp.status_code}): {resp.text[:200]}"
        )
    return resp.json(), {k: str(v) for k, v in resp.headers.items() if v is not None}, resp.status_code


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


def _persist_client_state(client: Client) -> None:
    """Persist fresh login state through SessionStore / settings_path / session_path."""
    persist = getattr(client, "_persist_state", None)
    if callable(persist):
        persist()
    else:
        settings_path = getattr(client, "settings_path", None)
        if settings_path is not None:
            client.dump_settings(settings_path)


def http_login(
    client: Client,
    username: str,
    password: str,
    *,
    passport_ticket: str | None = None,
    challenge_handler: Callable[[IDVChallenge], str | None] | None = None,
    verification_code_handler: Callable[[IDVChallenge], str | None] | None = None,
    totp_code_handler: Callable[[IDVChallenge], str | None] | None = None,
    otp_poller: IMAPOTPPoller | None = None,
) -> dict[str, Any]:
    """Perform pure-HTTP login against TikTok's regional passport endpoint.

    Updates `client.cookies`, `client.http.cookies`, and `client.ticket_guard` in place.
    Handles `4017` domain redirects and `2135` IDV 2FA challenges automatically.
    """
    region_type, field_name, normalized = _identifier_type_and_field(username)

    # 1. Warmup login page + TicketGuard cookie
    _ensure_login_warmup(client)

    # 2. Discover regional passport domain (also mints X-Ms-Token if missing)
    domain = discover_passport_region(client, normalized, region_type=region_type)
    path = "/passport/web/user/login/"

    def _post_login(
        target_domain: str,
        ticket: str | None,
        extra_body: dict[str, str] | None = None,
    ) -> tuple[dict[str, Any], dict[str, str], int]:
        body_str = build_login_body(
            normalized,
            password,
            aid=PASSPORT_AID,
            region=client.http.region,
            language=client.device.app_language.split("-")[0],
            locale=client.device.app_language,
            device_id=client.device_id,
            field_name=field_name,
        )
        if extra_body:
            body_str = f"{body_str}&{urlencode(extra_body)}"
        query_extra: dict[str, str] = {}
        if ticket:
            query_extra["passport_ticket"] = ticket
            query_extra["replayFromIdv"] = "true"
        query_params = _passport_common_query(client, query_extra)
        url = client.signer.sign(
            f"https://{target_domain}{path}?{urlencode(query_params)}", body=body_str
        )
        headers = {
            "User-Agent": client.ua,
            "Referer": LOGIN_PAGE_URL,
            "Origin": config.API_BASE,
            "Accept": "application/json, text/javascript",
            "Content-Type": "application/x-www-form-urlencoded",
            "x-tt-passport-csrf-token": _passport_csrf(client),
            **client.ticket_guard.sign_headers(path),
        }
        resp = client.http.session.post(
            url, data=body_str, headers=client.http.browser_headers("POST", url, headers), timeout=config.DEFAULT_TIMEOUT
        )
        client.http._ingest_set_cookie(resp)
        client.cookies = dict(client.http.cookies)
        client.ticket_guard.ingest_response_headers(resp.headers)

        if not resp.text.startswith("{"):
            raise exceptions.InvalidResponse(
                f"passport login returned non-JSON (status {resp.status_code}): {resp.text[:200]}"
            )
        return resp.json(), {k: str(v) for k, v in resp.headers.items() if v is not None}, resp.status_code

    payload, resp_headers, _ = _post_login(domain, passport_ticket)
    data = payload.get("data") or {}

    # Handle 4017 regional domain redirect (verified from 4253.88c68e5f.js)
    if str(data.get("error_code") or "") == "4017" and data.get("domain"):
        redirect_domain = str(data["domain"]).replace("https://", "").replace("http://", "").strip("/")
        new_params = data.get("new_params") if isinstance(data.get("new_params"), dict) else None
        domain = redirect_domain or domain
        payload, resp_headers, _ = _post_login(
            domain,
            passport_ticket,
            extra_body={str(k): str(v) for k, v in new_params.items()} if new_params else None,
        )
        data = payload.get("data") or {}

    if payload.get("message") == "success" and not data.get("error_code"):
        _persist_client_state(client)
        return data

    err_code = str(data.get("error_code") or resp_headers.get("bd-tt-error-code") or "")
    desc = str(data.get("description") or data.get("message") or payload.get("message") or "")
    err = _classify_passport_error(err_code, desc, resp_headers, domain=domain)

    # Automated or callback-driven IDV 2FA completion (TOTP or email)
    challenge: IDVChallenge | None = getattr(err, "challenge", None)
    if challenge is not None and not passport_ticket:
        verified_ticket: str | None = None
        channel_kinds = {ch.kind for ch in challenge.channels}
        if challenge_handler is not None:
            verified_ticket = challenge_handler(challenge)
        elif "totp" in channel_kinds and (
            totp_code_handler is not None
            or (verification_code_handler is not None and "email" not in channel_kinds)
        ):
            handler = totp_code_handler or verification_code_handler
            code = handler(challenge) if handler is not None else None
            if code:
                verified_ticket = verify_totp_2fa_code(
                    client, challenge.passport_ticket, code, domain=domain
                )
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
            payload2, resp_headers2, _ = _post_login(domain, verified_ticket)
            data2 = payload2.get("data") or {}
            if payload2.get("message") == "success" and not data2.get("error_code"):
                _persist_client_state(client)
                return data2
            err_code2 = str(data2.get("error_code") or resp_headers2.get("bd-tt-error-code") or "")
            desc2 = str(data2.get("description") or data2.get("message") or payload2.get("message") or "")
            raise _classify_passport_error(err_code2, desc2, resp_headers2, domain=domain)

    raise err


def start_qr_login(client: Client, *, next_url: str = config.API_BASE) -> QRLoginSession:
    """Request a TikTok login QR code via pure HTTP (`GET /passport/web/get_qrcode/`)."""
    _ensure_login_warmup(client)
    path = "/passport/web/get_qrcode/"
    qp = _passport_common_query(client, {"next": next_url, "service": next_url})
    url = client.signer.sign(f"{config.API_BASE}{path}?{urlencode(qp)}")
    r = client.http.session.get(
        url,
        headers=client.http.browser_headers("GET", url, {
            "Referer": QR_LOGIN_REFERER,
            "Accept": "application/json, text/javascript",
            **client.ticket_guard.sign_headers(path),
        }),
        timeout=config.DEFAULT_TIMEOUT,
    )
    client.http._ingest_set_cookie(r)
    client.ticket_guard.ingest_response_headers(r.headers)
    if not r.text.startswith("{"):
        raise exceptions.InvalidResponse(f"get_qrcode returned non-JSON ({r.status_code})")
    payload = r.json()
    data = payload.get("data") or {}
    token = str(data.get("token") or "")
    qr_b64 = str(data.get("qrcode") or "")
    if not token or not qr_b64:
        raise exceptions.LoginError(
            f"get_qrcode failed: {data.get('description') or payload.get('message')}",
            code=str(data.get("error_code") or ""),
        )
    return QRLoginSession(
        token=token,
        qrcode_png=base64.b64decode(qr_b64),
        qrcode_url=str(data.get("qrcode_index_url") or ""),
        expire_time=int(data.get("expire_time") or 0),
        app_name=str(data.get("app_name") or ""),
        ttwid_migration_ticket=str(data.get("ttwid_migration_ticket") or ""),
    )


def poll_qr_login(
    client: Client,
    qr: QRLoginSession,
    *,
    next_url: str = config.API_BASE,
    timeout: float = 180.0,
    poll_interval: float = 2.0,
    on_status: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Poll `GET /passport/web/check_qrconnect/` until the user confirms on the TikTok app."""
    path = "/passport/web/check_qrconnect/"
    deadline = time.monotonic() + timeout
    last_status = ""
    hosts = list(QR_POLL_HOSTS)

    while time.monotonic() < deadline:
        for host in list(hosts):
            qp = _passport_common_query(
                client,
                {"next": next_url, "service": next_url, "token": qr.token},
            )
            url = client.signer.sign(f"{host}{path}?{urlencode(qp)}")
            try:
                r = client.http.session.get(
                    url,
                    headers=client.http.browser_headers("GET", url, {
                        "Referer": QR_LOGIN_REFERER,
                        "Accept": "application/json, text/javascript",
                        **client.ticket_guard.sign_headers(path),
                    }),
                    timeout=config.DEFAULT_TIMEOUT,
                )
            except Exception:
                continue
            client.http._ingest_set_cookie(r)
            client.cookies = dict(client.http.cookies)
            client.ticket_guard.ingest_response_headers(r.headers)
            if not r.text.startswith("{"):
                continue
            payload = r.json()
            data = payload.get("data") or {}
            status = str(data.get("status") or "")
            if status and status != last_status:
                last_status = status
                if on_status:
                    on_status(status)
            if status == "scanned":
                # Pin subsequent polls to the region where the phone scanned
                hosts = [host]
            elif status == "confirmed":
                redirect_url = str(data.get("redirect_url") or "")
                if redirect_url:
                    r_redir = client.http.session.get(
                        redirect_url,
                        headers=client.http.browser_headers(
                            "GET", redirect_url, {"Accept": PAGE, "Referer": QR_LOGIN_REFERER}
                        ),
                        timeout=config.DEFAULT_TIMEOUT,
                    )
                    client.http._ingest_set_cookie(r_redir)
                    client.cookies = dict(client.http.cookies)
                _persist_client_state(client)
                return data
            elif status in ("expired", "refuse"):
                raise exceptions.LoginError(
                    f"QR login ended with status={status!r}", code=status
                )
        time.sleep(poll_interval)

    raise exceptions.LoginError(f"QR login timed out after {timeout}s (last status={last_status!r})")


def send_email_login_code(client: Client, email: str) -> tuple[str, dict[str, Any]]:
    """Send a passwordless email login code (`POST /passport/web/email/send_code/`, type=13).

    Returns `(passport_domain, response_data)`.
    """
    normalized = email.strip()
    _ensure_login_warmup(client)
    domain = discover_passport_region(client, normalized, region_type=2)
    payload, _, _ = _passport_post(
        client,
        domain,
        "/passport/web/email/send_code/",
        {
            "mix_mode": "1",
            "email": encode_credential(normalized),
            "type": encode_credential("13"),
            "fixed_mix_mode": "1",
        },
    )
    data = payload.get("data") or {}
    if payload.get("message") != "success" and data.get("error_code"):
        raise _classify_passport_error(
            str(data.get("error_code")),
            str(data.get("description") or ""),
            {},
            domain=domain,
        )
    return domain, data


def login_with_email_code(
    client: Client,
    email: str,
    code: str,
    *,
    domain: str | None = None,
) -> dict[str, Any]:
    """Complete passwordless email-code login (`POST /passport/web/email/code_login/`, ect_type=13)."""
    normalized = email.strip()
    target_domain = domain or discover_passport_region(client, normalized, region_type=2)
    payload, resp_headers, _ = _passport_post(
        client,
        target_domain,
        "/passport/web/email/code_login/",
        {
            "mix_mode": "1",
            "email": encode_credential(normalized),
            "code": encode_credential(code.strip()),
            "ect_type": "13",
            "fixed_mix_mode": "1",
        },
    )
    data = payload.get("data") or {}
    if payload.get("message") == "success" and not data.get("error_code"):
        _persist_client_state(client)
        return data
    raise _classify_passport_error(
        str(data.get("error_code") or resp_headers.get("bd-tt-error-code") or ""),
        str(data.get("description") or payload.get("message") or ""),
        resp_headers,
        domain=target_domain,
    )
