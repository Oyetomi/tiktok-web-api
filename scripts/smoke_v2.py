#!/usr/bin/env python3
"""Smoke test — auto-warmup, no manual /foryou call needed."""
import sys
sys.path.insert(0, "/Users/abbey/Desktop/tiktok-web-api")

from tiktokrapi import Client, config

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

# warmup=True (default) — Client will auto-mint fresh msToken
c = Client.from_session(
    "session.json",
    device_id="7626280729270388225",
    verify_fp="verify_monu301j_lEStaJAA_RGfa_4gVH_AE5g_eHJHhcp4ZRD3",
    ua=MOBILE_UA,
)

print("=== read: user_detail ===")
u = c.user_detail(unique_id="khaby.lame")
print(f"  ✓ {u.unique_id} | {u.nickname} | followers={u.stats.follower_count if u.stats else '?'}")

print("=== read: user_posts ===")
videos, cursor, has_more = c.user_posts(
    "MS4wLjABAAAAwAg0rSzO65WQfz4RzQgGv2Xdv108BgPXhRrrmNVIHQZ9PO8-flwwRtEppYTS0OjA", count=3
)
print(f"  ✓ {len(videos)} videos, cursor={cursor}, has_more={has_more}")
v = videos[0]
print(f"    first: id={v.id} desc={v.desc[:50]} likes={v.stats.digg_count}")

print("=== write: like + unlike ===")
r = c.like(v.id)
print(f"  ✓ like: status_code={r.get('status_code')} is_digg={r.get('is_digg')}")
r = c.unlike(v.id)
print(f"  ✓ unlike: status_code={r.get('status_code')} is_digg={r.get('is_digg')}")

c.close()
print("\n✓ all pass")
