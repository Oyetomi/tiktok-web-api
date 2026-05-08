#!/usr/bin/env python3
"""Recon script: connect to running Brave (CDP) and capture XHR/fetch events.

You drive Brave manually: open Inbox → send a test DM, then go to Profile →
edit bio → save. Script captures every request/response touching:
  - /api/im/  (DM endpoints)
  - /webcast/im/  (alt DM bus)
  - /api/user/info  /  /passport/web/user/  (profile edit)
  - generic /aweme/  writes
And dumps to recon_dms_profile.json.

Setup: Brave already running with --remote-debugging-port=9222.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from pathlib import Path

CDP_URL = "http://localhost:9222"
OUT = Path("/Users/abbey/Desktop/tiktok-web-api/recon_dms_profile.json")

# URL patterns to flag for capture
PATTERNS = [
    r"/api/im/",
    r"/api/v1/im/",
    r"/webcast/im/",
    r"/api/user/info",
    r"/passport/web/user/",
    r"/aweme/v1/im/",
    r"/api/profile/",
    r"/passport/web/account/",
    r"/api/account/",
    r"/api/user/profile/",
    r"/im/fetch/",
    r"/im/get_by_user/",
    r"/im/msg/send",
    r"/im/get_message",
    r"/im/conversation",
]
PAT_RE = re.compile("|".join(PATTERNS), re.I)


async def main():
    from playwright.async_api import async_playwright

    captured = []

    async with async_playwright() as pw:
        print(f"[+] connecting to Brave at {CDP_URL}")
        browser = await pw.chromium.connect_over_cdp(CDP_URL)
        context = browser.contexts[0]
        print(f"[+] context has {len(context.pages)} pages")

        def _flush():
            OUT.write_text(json.dumps(captured, indent=2))

        async def on_request(req):
            try:
                url = req.url
                if not PAT_RE.search(url):
                    return
                post_data = None
                try:
                    post_data = req.post_data
                except Exception:
                    pass
                captured.append({
                    "kind": "request",
                    "t": time.time(),
                    "method": req.method,
                    "url": url,
                    "headers": dict(await req.all_headers()),
                    "post_data": (post_data[:2000] if post_data else None),
                })
                _flush()
                print(f"[req] {req.method} {url[:140]}")
            except Exception as e:
                print(f"[req-err] {e}")

        async def on_response(resp):
            try:
                url = resp.url
                if not PAT_RE.search(url):
                    return
                body = ""
                try:
                    body = (await resp.text())[:4000]
                except Exception:
                    pass
                captured.append({
                    "kind": "response",
                    "t": time.time(),
                    "status": resp.status,
                    "url": url,
                    "headers": dict(await resp.all_headers()),
                    "body_preview": body,
                })
                _flush()
                print(f"[resp {resp.status}] {url[:140]}")
            except Exception as e:
                print(f"[resp-err] {e}")

        def attach(page):
            page.on("request", lambda r: asyncio.create_task(on_request(r)))
            page.on("response", lambda r: asyncio.create_task(on_response(r)))
            print(f"[+] attached to page: {page.url}")

        for p in context.pages:
            attach(p)
        context.on("page", attach)

        print("\n=== READY ===")
        print("Now drive Brave manually:")
        print("  1. Go to https://www.tiktok.com/messages — open a chat — send a test DM")
        print("  2. Go to your profile — Edit profile — change bio — Save")
        print("  3. (Optional) Read a conversation, mark it as read")
        print("Script will capture for 5 minutes, or until you Ctrl+C.\n")

        deadline = time.time() + 300
        last_count = 0
        try:
            while time.time() < deadline:
                await asyncio.sleep(2)
                if len(captured) != last_count:
                    last_count = len(captured)
                    print(f"  ... {last_count} events captured")
        except KeyboardInterrupt:
            print("\n[+] interrupted")

        OUT.write_text(json.dumps(captured, indent=2))
        print(f"[+] wrote {len(captured)} events → {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
