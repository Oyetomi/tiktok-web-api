#!/usr/bin/env python3
"""Live smoke test against TikTok API using library + warmup."""
import sys
sys.path.insert(0, "/Users/abbey/Desktop/tiktok-web-api")
import json

from curl_cffi import requests
from tiktokrapi import Client, exceptions, config

# Override config to match captured Brave-mobile session
MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 6.0; Nexus 5 Build/MRA58N) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/145.0.0.0 Mobile Safari/537.36"
)
config.UA = MOBILE_UA
config.OS = "android"
config.DEVICE_PLATFORM = "web_mobile"
config.SCREEN_WIDTH = 1461
config.SCREEN_HEIGHT = 1318
config.BROWSER_VERSION = (
    "5.0 (Linux; Android 6.0; Nexus 5 Build/MRA58N) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 "
    "Mobile Safari/537.36"
)

# Step 1: warmup /foryou to mint fresh msToken
cookies = {c["name"]: c["value"] for c in json.loads(open("session.json").read())}
s = requests.Session(impersonate="chrome131")
s.cookies.update(cookies)
print("[*] warming up /foryou ...")
r0 = s.get("https://www.tiktok.com/foryou", headers={"User-Agent": MOBILE_UA}, timeout=20)
print(f"    /foryou: {r0.status_code} ({len(r0.text)} bytes)")
fresh_ms = next(
    (c.value for c in s.cookies.jar if c.name == "msToken" and c.domain == "www.tiktok.com"),
    None,
)
print(f"    fresh msToken: {fresh_ms[:30] if fresh_ms else 'NONE'}")

# Update session.json with the fresh msToken
new_cookies = []
for c in json.loads(open("session.json").read()):
    if c["name"] == "msToken" and fresh_ms:
        c["value"] = fresh_ms
    new_cookies.append(c)
with open("session.json", "w") as f:
    json.dump(new_cookies, f, indent=2)

# Now build Client
c = Client.from_session(
    "session.json",
    device_id="7626280729270388225",
    verify_fp="verify_monu301j_lEStaJAA_RGfa_4gVH_AE5g_eHJHhcp4ZRD3",
    ua=MOBILE_UA,
)

# Test 1: user_detail
print("\n=== TEST 1: user_detail(unique_id='khaby.lame') ===")
try:
    u = c.user_detail(unique_id="khaby.lame")
    print(f"  ✓ {u.unique_id} | {u.nickname} | followers={u.stats.follower_count if u.stats else '?'}")
except Exception as e:
    print(f"  ✗ {type(e).__name__}: {e}")

# Test 2: user_posts
print("\n=== TEST 2: user_posts ===")
try:
    sec_uid = "MS4wLjABAAAAwAg0rSzO65WQfz4RzQgGv2Xdv108BgPXhRrrmNVIHQZ9PO8-flwwRtEppYTS0OjA"
    videos, cursor, has_more = c.user_posts(sec_uid, count=5)
    print(f"  ✓ got {len(videos)} videos, cursor={cursor}, has_more={has_more}")
    if videos:
        v = videos[0]
        print(f"    first: id={v.id} desc={v.desc[:50]} likes={v.stats.digg_count if v.stats else '?'}")
        target_video = v
    else:
        target_video = None
except Exception as e:
    print(f"  ✗ {type(e).__name__}: {e}")
    target_video = None

# Test 3: like + unlike
if target_video:
    print(f"\n=== TEST 3: like/unlike video {target_video.id} ===")
    try:
        r = c.like(target_video.id)
        print(f"  ✓ like: status_code={r.get('status_code')} is_digg={r.get('is_digg')}")
    except Exception as e:
        print(f"  ✗ like: {type(e).__name__}: {e}")
    try:
        r = c.unlike(target_video.id)
        print(f"  ✓ unlike: status_code={r.get('status_code')} is_digg={r.get('is_digg')}")
    except Exception as e:
        print(f"  ✗ unlike: {type(e).__name__}: {e}")

# Test 4: search
print("\n=== TEST 4: search('cats') ===")
try:
    res = c.search("cats")
    items = res.get("data", res.get("itemList", []))
    print(f"  ✓ data keys: {list(res.keys())[:8]}")
except Exception as e:
    print(f"  ✗ {type(e).__name__}: {e}")

c.close()
print("\n✓ done")
