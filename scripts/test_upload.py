#!/usr/bin/env python3
"""Live upload test."""
import sys
sys.path.insert(0, "/Users/abbey/Desktop/tiktok-web-api")

from tiktokrapi import Client, config

DESKTOP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
)
config.UA = DESKTOP_UA
config.OS = "mac"
config.DEVICE_PLATFORM = "web_pc"
config.BROWSER_VERSION = (
    "5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
)

c = Client.from_session(
    "session.json",
    device_id="7626280729270388225",
    verify_fp="verify_monu301j_lEStaJAA_RGfa_4gVH_AE5g_eHJHhcp4ZRD3",
    ua=DESKTOP_UA,
)

print("=== upload test.mp4 ===")
try:
    r = c.upload(
        "test.mp4",
        caption="hello world #fyp",
        visibility=2,  # private — don't spam followers
    )
    print(f"  ✓ {r}")
except Exception as e:
    print(f"  ✗ {type(e).__name__}: {e}")

c.close()
