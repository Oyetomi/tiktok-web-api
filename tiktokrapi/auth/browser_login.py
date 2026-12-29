"""Zero-dependency real-browser (Chrome/Brave) CDP login orchestrator.

Uses the user's installed Brave/Chrome/Chromium binary over local DevTools Protocol
(stdlib socket only — no Playwright required), so TikTok's `webmssdk.js` VM runs
natively (`/web/report`, `X-Dynosaur`, `TicketGuard`, `X-Bogus`, `X-Gnarly`).

Never attempts to solve or bypass CAPTCHAs: if a CAPTCHA appears in visible mode,
pauses so the user can complete it directly; in headless mode, raises `CaptchaRequired`.
"""
from __future__ import annotations

import contextlib
import json
import platform
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from ..exceptions import (
    AccountLocked,
    CaptchaRequired,
    LoginError,
    LoginRateLimited,
    WrongCredentials,
)
from ..settings import ClientSettings, DeviceProfile
from .cdp import _select_cdp_target, _SimpleCDPClient

if TYPE_CHECKING:
    from .imap_otp import IMAPOTPPoller

LOGIN_URL = "https://www.tiktok.com/login/phone-or-email/email"

_ERROR_MAP: tuple[tuple[str, type[LoginError]], ...] = (
    ("maximum number of attempts", LoginRateLimited),
    ("too many attempts", LoginRateLimited),
    ("try again later", LoginRateLimited),
    ("incorrect password", WrongCredentials),
    ("password is incorrect", WrongCredentials),
    ("account doesn't exist", WrongCredentials),
    ("user does not exist", WrongCredentials),
    ("account suspended", AccountLocked),
    ("under review", AccountLocked),
)


def find_browser_binary(preferred: str | None = None) -> str | None:
    """Locate an installed real Chromium-based browser (Brave, Chrome, Chromium, Edge)."""
    if preferred:
        p = Path(preferred)
        if p.exists():
            return str(p)
        found = shutil.which(preferred)
        if found:
            return found

    sys_name = platform.system()
    candidates: list[str] = []
    if sys_name == "Darwin":
        candidates = [
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ]
    elif sys_name == "Windows":
        local_app = Path.home() / "AppData" / "Local"
        candidates = [
            str(local_app / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe"),
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        ]
    else:
        candidates = [
            "brave-browser",
            "google-chrome",
            "google-chrome-stable",
            "chromium",
            "chromium-browser",
            "microsoft-edge",
        ]

    for c in candidates:
        if Path(c).exists():
            return c
        w = shutil.which(c)
        if w:
            return w
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_cdp(port: int, timeout: float = 15.0) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/json"
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=1.5)
            if r.status_code == 200:
                targets = r.json()
                if any(t.get("type") == "page" and t.get("webSocketDebuggerUrl") for t in targets):
                    return targets
        except Exception:
            pass
        time.sleep(0.25)
    raise LoginError(f"Browser CDP did not become ready on 127.0.0.1:{port} within {timeout}s")


def _eval(cdp: _SimpleCDPClient, expr: str) -> Any:
    res = cdp.call(
        "Runtime.evaluate",
        {"expression": expr, "returnByValue": True, "awaitPromise": False},
    )
    return (res.get("result") or {}).get("value")


def _click_selector(cdp: _SimpleCDPClient, selector: str) -> bool:
    js = f"""(() => {{
        const el = document.querySelector({json.dumps(selector)});
        if (!el) return null;
        el.scrollIntoView({{block: "center"}});
        const r = el.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) return null;
        return {{x: r.left + r.width / 2, y: r.top + r.height / 2}};
    }})()"""
    pt = _eval(cdp, js)
    if not isinstance(pt, dict):
        return False
    x, y = float(pt["x"]), float(pt["y"])
    cdp.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    cdp.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
    cdp.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
    return True


def _type_into_selector(cdp: _SimpleCDPClient, selector: str, text: str) -> bool:
    if not _click_selector(cdp, selector):
        return False
    time.sleep(0.2)
    cdp.call("Input.insertText", {"text": text})
    return True


def _get_tiktok_cookies(cdp: _SimpleCDPClient) -> dict[str, str]:
    res = cdp.call("Network.getAllCookies")
    out: dict[str, str] = {}
    for c in res.get("cookies") or []:
        domain = str(c.get("domain") or "").lower()
        name = str(c.get("name") or "")
        val = str(c.get("value") or "")
        if "tiktok.com" in domain and name and val:
            out[name] = val
    return out


def _classify_surface_error(text: str) -> type[LoginError] | None:
    lower = text.lower()
    for needle, exc_cls in _ERROR_MAP:
        if needle in lower:
            return exc_cls
    return None


def browser_login(
    username: str,
    password: str,
    *,
    browser_path: str | None = None,
    profile_dir: str | Path | None = None,
    headless: bool = False,
    proxy: str | None = None,
    timeout: float = 180.0,
    otp_poller: IMAPOTPPoller | None = None,
    verification_code_handler: Callable[[str], str | None] | None = None,
    verbose: bool = True,
) -> ClientSettings:
    """Log into TikTok via a real installed Chrome/Brave browser over CDP.

    Returns a populated `ClientSettings` (cookies + matching UA + verify_fp).
    """
    binary = find_browser_binary(browser_path)
    if not binary:
        raise LoginError(
            "No supported browser found (Brave, Chrome, Chromium, or Edge). "
            "Pass `browser_path=` explicitly."
        )

    def log(msg: str) -> None:
        if verbose:
            print(f"[browser-login] {msg}", flush=True)

    port = _pick_free_port()
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    if profile_dir:
        user_data_dir = str(Path(profile_dir).expanduser().resolve())
        Path(user_data_dir).mkdir(parents=True, exist_ok=True)
    else:
        temp_dir = tempfile.TemporaryDirectory(prefix="tiktokrapi_browser_")
        user_data_dir = temp_dir.name

    cmd = [
        binary,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-blink-features=AutomationControlled",
        "--window-size=1280,840",
    ]
    if headless:
        cmd.append("--headless=new")
    if proxy:
        cmd.append(f"--proxy-server={proxy}")
    cmd.append(LOGIN_URL)

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        targets = _wait_for_cdp(port, timeout=20.0)
        target = _select_cdp_target(targets)
        ws_url = str(target["webSocketDebuggerUrl"])

        with _SimpleCDPClient(ws_url, timeout=15.0) as cdp:
            cdp.call("Page.enable")
            cdp.call("Runtime.enable")
            cdp.call("Network.enable")

            # Wait for username input (or already logged in if persistent profile)
            login_started_ts = time.time()
            deadline = time.monotonic() + timeout
            form_submitted = False
            otp_handled = False
            captcha_announced = False
            last_err = ""

            while time.monotonic() < deadline:
                cookies = _get_tiktok_cookies(cdp)
                if cookies.get("sessionid") or cookies.get("sid_tt"):
                    ua = str(_eval(cdp, "navigator.userAgent") or "")
                    device = (
                        DeviceProfile.mobile_android()
                        if "Android" in ua or "Mobile" in ua
                        else DeviceProfile.desktop_mac()
                    )
                    if ua:
                        device.ua = ua
                        if ua.startswith("Mozilla/"):
                            device.browser_version = ua[len("Mozilla/") :]
                    log(f"logged in ({len(cookies)} cookies captured)")
                    return ClientSettings(
                        cookies=cookies,
                        device=device,
                        verify_fp=cookies.get("s_v_web_id", ""),
                        proxy=proxy,
                    )

                if not form_submitted:
                    ready = _eval(
                        cdp,
                        'Boolean(document.querySelector("input[name=\\"username\\"]") && document.querySelector("input[type=\\"password\\"]"))',
                    )
                    if ready:
                        # Allow webmssdk.js to finish initial /web/report
                        time.sleep(2.5)
                        # Dismiss cookie banner if present
                        _eval(
                            cdp,
                            """(() => {
                                const btns = Array.from(document.querySelectorAll('button'));
                                const b = btns.find(x => /allow all|accept all/i.test(x.innerText || ''));
                                if (b) b.click();
                            })()""",
                        )
                        time.sleep(0.5)
                        log("filling credentials in real browser...")
                        _type_into_selector(cdp, 'input[name="username"]', username)
                        time.sleep(0.6)
                        _type_into_selector(cdp, 'input[type="password"]', password)
                        time.sleep(0.8)
                        _click_selector(cdp, 'button[type="submit"]')
                        form_submitted = True
                        log("submitted login form")
                        time.sleep(2.0)
                        continue

                # Check CAPTCHA visibility (never bypass/solve; let user complete in visible window)
                has_captcha = bool(
                    _eval(
                        cdp,
                        'Boolean(document.querySelector(".captcha-verify-container, [class*=\\"captcha-verify\\"]"))',
                    )
                )
                if has_captcha:
                    if headless:
                        raise CaptchaRequired(
                            "TikTok presented a CAPTCHA in headless mode. Retry with headless=False."
                        )
                    if not captcha_announced:
                        log("CAPTCHA shown — complete it in the browser window; waiting...")
                        captcha_announced = True
                    time.sleep(1.5)
                    continue

                # Check IDV / email 2FA screen
                if form_submitted and not otp_handled:
                    otp_ready = bool(
                        _eval(
                            cdp,
                            'Boolean(document.querySelector("input[placeholder*=\\"6-digit\\"], input[autocomplete=\\"one-time-code\\"]"))',
                        )
                    )
                    if otp_ready and (verification_code_handler or otp_poller):
                        log("OTP input detected — retrieving 6-digit code...")
                        code = (
                            verification_code_handler("email")
                            if verification_code_handler is not None
                            else otp_poller.wait_for_code(timeout=120, since_ts=login_started_ts)  # type: ignore[union-attr]
                        )
                        if code:
                            _type_into_selector(
                                cdp,
                                'input[placeholder*="6-digit"], input[autocomplete="one-time-code"]',
                                code.strip(),
                            )
                            time.sleep(0.5)
                            _eval(
                                cdp,
                                """(() => {
                                    const btns = Array.from(document.querySelectorAll('button'));
                                    const b = btns.find(x => /next|verify|submit/i.test(x.innerText || ''));
                                    if (b) b.click();
                                })()""",
                            )
                            otp_handled = True
                            log("submitted 6-digit OTP code")
                            time.sleep(2.0)
                            continue

                # Check visible login error text (body-text scan avoids brittle CSS class names)
                body_txt = str(_eval(cdp, "(document.body && document.body.innerText) || ''") or "")
                if body_txt:
                    exc_cls = _classify_surface_error(body_txt)
                    if exc_cls:
                        matched_line = next(
                            (
                                ln.strip()
                                for ln in body_txt.splitlines()
                                if _classify_surface_error(ln) is exc_cls
                            ),
                            exc_cls.__name__,
                        )
                        if matched_line != last_err:
                            last_err = matched_line
                            raise exc_cls(
                                f"Browser login error: {matched_line}",
                                code=exc_cls.__name__,
                                surface_message=matched_line,
                            )

                time.sleep(1.0)

        raise LoginError(f"Browser login did not obtain sessionid within {timeout}s")
    finally:
        with contextlib.suppress(Exception):
            proc.terminate()
            proc.wait(timeout=3.0)
        with contextlib.suppress(Exception):
            if proc.poll() is None:
                proc.kill()
        if temp_dir is not None:
            with contextlib.suppress(Exception):
                temp_dir.cleanup()
