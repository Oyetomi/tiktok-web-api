#!/usr/bin/env python3
"""Login via CDP into real Brave (same fingerprint as manual browser).

Setup (one-time, run in another terminal):
  pkill -f "Brave Browser"
  /Applications/Brave\\ Browser.app/Contents/MacOS/Brave\\ Browser \\
    --remote-debugging-port=9222 \\
    --user-data-dir=/tmp/brave-tt

Then run this script. It:
  - Connects via CDP to running Brave
  - Reuses existing default context (real Brave fingerprint, no init scripts)
  - Opens login page, fills creds, waits for success/captcha/OTP
  - Harvests cookies → session.json

If you're already logged in inside Brave, script just harvests cookies and exits.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "/Users/abbey/Desktop/tiktok-web-api")

import os
CDP_URL = os.environ.get("CDP_URL", "http://localhost:9222")
OUT_PATH = Path(os.environ.get("OUT_PATH", "/Users/abbey/Desktop/tiktok-web-api/session.json"))
USERNAME = os.environ["TT_USER"]
PASSWORD = os.environ["TT_PASS"]


async def harvest(context, label: str) -> dict[str, str]:
    cookies_raw = await context.cookies()
    out = {c["name"]: c["value"] for c in cookies_raw}
    if "sessionid" in out:
        OUT_PATH.write_text(json.dumps(cookies_raw, indent=2))
        print(f"[{label}] saved {len(cookies_raw)} cookies (sessionid present) → {OUT_PATH}")
    else:
        print(f"[{label}] no sessionid yet ({len(cookies_raw)} cookies)")
    return out


async def main():
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        print(f"[+] connecting to Brave at {CDP_URL}")
        try:
            browser = await pw.chromium.connect_over_cdp(CDP_URL)
        except Exception as e:
            print(f"[!] cannot connect: {e}")
            print("[!] start Brave with: --remote-debugging-port=9222 --user-data-dir=/tmp/brave-tt")
            return

        contexts = browser.contexts
        if not contexts:
            print("[!] no existing context")
            return
        context = contexts[0]
        print(f"[+] reusing context, {len(context.pages)} pages open")

        # Quick check: maybe already logged in
        cookies = await harvest(context, "preflight")
        if "sessionid" in cookies and len(cookies.get("sessionid", "")) > 10:
            print("[+] already logged in. done.")
            return

        # Open login page in new tab
        page = await context.new_page()
        page.on("console", lambda m: print(f"[con/{m.type}] {m.text[:200]}", flush=True) if m.type == "error" else None)
        page.on("response", lambda r: print(f"[xhr] {r.status} {r.url[:120]}") if "/passport/" in r.url else None)

        print("[+] navigating to login")
        await page.goto(
            "https://www.tiktok.com/login/phone-or-email/email",
            wait_until="networkidle", timeout=60000,
        )
        await asyncio.sleep(2)

        try:
            await page.click("button:has-text('Allow all')", timeout=4000)
            await asyncio.sleep(1)
        except Exception:
            pass

        try:
            await page.wait_for_selector("input[name='username']", state="visible", timeout=15000)
        except Exception:
            print("[!] username input never appeared. URL:", page.url)
            print("[!] page may already redirect; retry harvest in 5s")
            await asyncio.sleep(5)
            await harvest(context, "post-redirect")
            return

        await asyncio.sleep(1)
        await page.click("input[name='username']")
        await page.type("input[name='username']", USERNAME, delay=80)
        await asyncio.sleep(1)
        await page.click("input[type='password']")
        await page.type("input[type='password']", PASSWORD, delay=80)
        await asyncio.sleep(1)

        try:
            await page.wait_for_selector("button[type='submit']:not([disabled])", timeout=10000)
        except Exception:
            pass
        await page.click("button[type='submit']")
        print("[+] clicked login")

        # Wait for success / captcha / OTP. User can solve captcha manually in Brave.
        deadline = time.time() + 60
        last_url = ""
        while time.time() < deadline:
            await asyncio.sleep(2)
            try:
                url = page.url
            except Exception:
                break
            if url != last_url:
                print(f"[…] url={url}")
                last_url = url
            if "/foryou" in url or "/following" in url or url.rstrip("/") == "https://www.tiktok.com":
                print("[+] success redirect")
                break
            # Captcha visible? Tell user
            try:
                cap = await page.query_selector(".captcha-verify-container, [class*='captcha-verify']")
                if cap and await cap.is_visible():
                    print("[!] CAPTCHA visible — solve it manually in the Brave window")
            except Exception:
                pass

        await asyncio.sleep(2)
        await harvest(context, "final")
        print("[+] done. (Brave kept running so you can re-use the session)")


if __name__ == "__main__":
    asyncio.run(main())
