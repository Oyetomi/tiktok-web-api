#!/usr/bin/env python3
"""Live login test — opens visible browser via residential proxy.

Reads credentials from environment variables (see .env.example).
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tiktokrapi.auth import login, AntiCaptchaSolver

USERNAME = os.environ["TT_USER"]
PASSWORD = os.environ["TT_PASS"]
ANTI_CAPTCHA_KEY = os.environ["ANTI_CAPTCHA_KEY"]
OUT_PATH = os.environ.get(
    "OUT_PATH",
    str(Path(__file__).resolve().parent.parent / "session.json"),
)

cookies = login(
    username=USERNAME,
    password=PASSWORD,
    out_path=OUT_PATH,
    captcha_solver=AntiCaptchaSolver(ANTI_CAPTCHA_KEY),
    otp_poller=None,
    headless=True,
    timeout_ms=300_000,
)
print(f"\n[+] saved {len(cookies)} cookies to {OUT_PATH}")
print(f"[+] msToken present: {bool(cookies.get('msToken'))}")
print(f"[+] sessionid present: {bool(cookies.get('sessionid'))}")
