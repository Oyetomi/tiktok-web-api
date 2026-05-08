#!/usr/bin/env python3
"""Probe project/create endpoint with variants."""
import sys, secrets, string, json
sys.path.insert(0, "/Users/abbey/Desktop/tiktok-web-api")

from tiktokrapi import Client, config

DESKTOP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
)
config.UA = DESKTOP_UA
config.OS = "mac"
config.DEVICE_PLATFORM = "web_pc"

c = Client.from_session(
    "session.json",
    device_id="7626280729270388225",
    verify_fp="verify_monu301j_lEStaJAA_RGfa_4gVH_AE5g_eHJHhcp4ZRD3",
    ua=DESKTOP_UA,
)

# Warm up studio page first to get upload-scope msToken
print("=== warm up tiktokstudio ===")
r = c.http.session.get(
    "https://www.tiktok.com/tiktokstudio/upload",
    headers={"User-Agent": c.ua, "Accept": "text/html"},
    timeout=20,
)
print("studio status:", r.status_code, "msToken from cookies:", c.http.cookies.get("msToken", "")[:20])
c.http._ingest_set_cookie(r)

def cid():
    chars = string.ascii_letters + string.digits + "_"
    return "".join(secrets.choice(chars) for _ in range(21))

# Variant A: bare URL like our code
print("\n=== A: bare URL POST ===")
url_a = f"https://www.tiktok.com/api/v1/web/project/create/?creation_id={cid()}&type=1&aid=1988"
r = c.http.session.post(url_a, headers={"User-Agent": c.ua, "Referer": "https://www.tiktok.com/tiktokstudio/upload"}, timeout=20)
print(r.status_code, r.text[:400])

# Variant B: signed with full base params (like normal API call), POST
print("\n=== B: signed full params POST ===")
try:
    r = c.http.request(
        "/api/v1/web/project/create/",
        method="POST",
        params={"creation_id": cid(), "type": "1"},
        from_page="upload",
        device_id="7626280729270388225",
        verify_fp="verify_monu301j_lEStaJAA_RGfa_4gVH_AE5g_eHJHhcp4ZRD3",
        referer="https://www.tiktok.com/tiktokstudio/upload",
    )
    print(r)
except Exception as e:
    print("ERR", type(e).__name__, e)

# Variant C: try /tiktok/web/project/create/v1/ (newer style, matches post endpoint)
print("\n=== C: /tiktok/web/project/create/v1/ signed ===")
try:
    r = c.http.request(
        "/tiktok/web/project/create/v1/",
        method="POST",
        params={"creation_id": cid(), "type": "1"},
        from_page="upload",
        device_id="7626280729270388225",
        verify_fp="verify_monu301j_lEStaJAA_RGfa_4gVH_AE5g_eHJHhcp4ZRD3",
        referer="https://www.tiktok.com/tiktokstudio/upload",
    )
    print(r)
except Exception as e:
    print("ERR", type(e).__name__, e)

# Variant D: signed bare style (creation_id + type + aid only) but signed
print("\n=== D: minimal params SIGNED ===")
from tiktokrapi.utils import merge_url
ms = c.http.cookies.get("msToken", "")
base_url = merge_url(
    "https://www.tiktok.com/api/v1/web/project/create/",
    {"creation_id": cid(), "type": "1", "aid": "1988", "msToken": ms},
)
signed = c.signer.sign(base_url)
print("signed url:", signed[:300])
r = c.http.session.post(
    signed,
    headers={
        "User-Agent": c.ua,
        "Referer": "https://www.tiktok.com/tiktokstudio/upload",
        "Accept": "application/json",
    },
    timeout=20,
)
print(r.status_code, r.text[:400])

c.close()
