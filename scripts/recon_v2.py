#!/usr/bin/env python3
"""Recon v2: capture ALL writes (POST/PUT/DELETE) + relevant GETs + WS frames.

Wider net than v1 — catches profile edit (any path) and finds DM bus (likely WSS).
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from pathlib import Path

CDP_URL = "http://localhost:9222"
OUT = Path("/Users/abbey/Desktop/tiktok-web-api/recon_v2.json")

# GETs we care about (writes are always captured)
GET_PATTERNS = re.compile(
    r"/api/im/|/webcast/im/|/api/user/|/passport/web/user/|/aweme/v1/web/commit/|"
    r"/api/profile/|/account/|/commit/user/|/tiktok/web/account/",
    re.I,
)


async def main():
    from playwright.async_api import async_playwright

    captured = []

    async with async_playwright() as pw:
        print(f"[+] connecting to Brave at {CDP_URL}")
        browser = await pw.chromium.connect_over_cdp(CDP_URL)
        context = browser.contexts[0]
        print(f"[+] context has {len(context.pages)} pages")

        def flush():
            OUT.write_text(json.dumps(captured, indent=2))

        def should_capture(req_or_url, method=None):
            url = req_or_url if isinstance(req_or_url, str) else req_or_url.url
            if "tiktok" not in url and "byted" not in url and "tiktokv" not in url:
                return False
            if method and method != "GET":
                return True  # all writes
            return bool(GET_PATTERNS.search(url))

        async def on_request(req):
            try:
                if not should_capture(req, req.method):
                    return
                post_data = None
                try:
                    post_data = req.post_data
                except Exception:
                    pass
                if not post_data:
                    try:
                        buf = req.post_data_buffer
                        if buf:
                            post_data = buf.decode("utf-8", errors="replace")
                    except Exception:
                        pass
                captured.append({
                    "kind": "request",
                    "t": time.time(),
                    "method": req.method,
                    "url": req.url,
                    "headers": dict(await req.all_headers()),
                    "post_data": post_data[:3000] if post_data else None,
                })
                flush()
                print(f"[req] {req.method} {req.url[:140]}")
            except Exception as e:
                print(f"[req-err] {e}")

        async def on_response(resp):
            try:
                if not should_capture(resp.url, resp.request.method):
                    return
                body = ""
                try:
                    body = (await resp.text())[:5000]
                except Exception:
                    pass
                captured.append({
                    "kind": "response",
                    "t": time.time(),
                    "status": resp.status,
                    "url": resp.url,
                    "method": resp.request.method,
                    "headers": dict(await resp.all_headers()),
                    "body_preview": body,
                })
                flush()
                print(f"[resp {resp.status}] {resp.request.method} {resp.url[:140]}")
            except Exception as e:
                print(f"[resp-err] {e}")

        async def on_websocket(ws):
            captured.append({"kind": "ws.open", "t": time.time(), "url": ws.url})
            flush()
            print(f"[ws] OPEN {ws.url[:140]}")

            ws.on("framesent", lambda payload: (
                captured.append({
                    "kind": "ws.send", "t": time.time(), "url": ws.url,
                    "payload_preview": (payload[:1000] if isinstance(payload, str) else f"BIN:{len(payload)}"),
                }),
                flush(),
                print(f"[ws-send] {ws.url[:60]} {(payload[:80] if isinstance(payload,str) else 'BIN:'+str(len(payload)))}"),
            ))
            ws.on("framereceived", lambda payload: (
                captured.append({
                    "kind": "ws.recv", "t": time.time(), "url": ws.url,
                    "payload_preview": (payload[:1000] if isinstance(payload, str) else f"BIN:{len(payload)}"),
                }),
                flush(),
                print(f"[ws-recv] {ws.url[:60]} {(payload[:80] if isinstance(payload,str) else 'BIN:'+str(len(payload)))}"),
            ))
            ws.on("close", lambda: (
                captured.append({"kind": "ws.close", "t": time.time(), "url": ws.url}),
                flush(),
                print(f"[ws] CLOSE {ws.url[:60]}"),
            ))

        def attach(page):
            page.on("request", lambda r: asyncio.create_task(on_request(r)))
            page.on("response", lambda r: asyncio.create_task(on_response(r)))
            page.on("websocket", lambda ws: asyncio.create_task(on_websocket(ws)))
            print(f"[+] attached: {page.url}")

        for p in context.pages:
            attach(p)
        context.on("page", attach)

        print("\n=== READY (v2: all writes + WS) ===")
        print("Drive Brave: messages → send DM, profile → edit bio → save")
        print("Runs 5min. Ctrl+C earlier to dump.\n")

        try:
            await asyncio.sleep(300)
        except KeyboardInterrupt:
            pass

        flush()
        print(f"[+] {len(captured)} events → {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
