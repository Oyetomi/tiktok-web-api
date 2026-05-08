#!/usr/bin/env python3
"""Probe what Set-Cookie headers TikTok returns on accepted vs rejected requests."""
import sys
sys.path.insert(0, "/Users/abbey/Desktop/tiktok-web-api")

import json
from curl_cffi import requests

cookies = {c["name"]: c["value"] for c in json.loads(open("/Users/abbey/Desktop/tiktok-web-api/session.json").read())}

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"

s = requests.Session(impersonate="chrome131")
s.cookies.update(cookies)

# Hit a profile HTML page (no signing, just cookies) — TikTok often rotates msToken via Set-Cookie here
print("=== Probe 1: HTML page /foryou (no sign needed) ===")
r = s.get(
    "https://www.tiktok.com/foryou",
    headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml"},
    timeout=20,
)
print(f"  status={r.status_code} body_len={len(r.text)}")
print(f"  cookies in jar after: {[c.name for c in r.cookies.jar]}")
ms_tokens = [c for c in r.cookies.jar if c.name == "msToken"]
print(f"  msToken in response: {len(ms_tokens)}")
for c in ms_tokens:
    print(f"    domain={c.domain} value={c.value[:30]}... (was {cookies.get('msToken','')[:30]}...)")
    print(f"    same as input? {c.value == cookies.get('msToken')}")

# Try /api/user/detail/ with signed URL — TikTok's typical signed endpoint
print("\n=== Probe 2: user/detail signed (will likely reject) ===")
from tiktokrapi.signer import Signer
from tiktokrapi.config import UA as CFG_UA

sig = Signer(CFG_UA)
url = (
    "https://www.tiktok.com/api/user/detail/"
    "?aid=1988&app_language=en-GB&app_name=tiktok_web&channel=tiktok_web"
    "&device_platform=web_pc&from_page=user&os=mac&user_is_login=true"
    "&uniqueId=khaby.lame&device_id=7637222244732650776"
    "&msToken=" + cookies.get("msToken", "")
)
signed = sig.sign(url)
r = s.get(signed, headers={"User-Agent": UA, "Referer": "https://www.tiktok.com/@khaby.lame", "Accept": "*/*"}, timeout=20)
print(f"  status={r.status_code} body_len={len(r.text)}")
print(f"  cookies in jar after: {[c.name for c in r.cookies.jar]}")
ms_after = [c for c in r.cookies.jar if c.name == "msToken"]
for c in ms_after:
    print(f"    msToken: {c.value[:30]}... was {cookies.get('msToken','')[:30]}...")
    print(f"    same as input? {c.value == cookies.get('msToken')}")
sig.close()
