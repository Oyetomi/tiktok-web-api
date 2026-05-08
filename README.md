# tiktokrapi

Modern instagrapi-style TikTok web API client for Python.

Pure Python + small Node subprocess for X-Bogus / X-Gnarly signing.
No Chromium at runtime. Auto-rotating msToken via Set-Cookie + warmup.

## Quick start

```python
from tiktokrapi import Client

c = Client.from_session("session.json")  # cookies exported from logged-in browser

# Reads
videos, cursor, has_more = c.user_posts(
    "MS4wLjABAAAAwAg0rSzO65WQfz4RzQgGv2Xdv108BgPXhRrrmNVIHQZ9PO8-flwwRtEppYTS0OjA"
)
fyp = c.fyp(count=10)
user = c.user_detail(unique_id="khaby.lame")
results = c.search("cats")  # WIP — needs more session state

# Writes
c.like(videos[0].id)
c.unlike(videos[0].id)
c.comment(videos[0].id, "great")
c.follow(user_id=user.id, sec_user_id=user.sec_uid)
c.favorite(videos[0].id, sec_uid=videos[0].author.sec_uid)
```

## Install

Python ≥ 3.10, Node.js ≥ 18 (for the signer).

```bash
pip install -e .
```

Optional extras:
- `pip install 'tiktokrapi[browser]'` — Playwright for assisted login
- `pip install 'tiktokrapi[captcha]'` — OpenCV for slider solver
- `pip install 'tiktokrapi[all]'` — both

## Session export

Easiest: log into TikTok in your real browser (Brave/Chrome), use **Cookie-Editor** extension to export. Save as `session.json`:

```json
[
  {"name": "sessionid", "value": "...", "domain": ".tiktok.com", "path": "/"},
  {"name": "msToken", "value": "...", "domain": ".tiktok.com", "path": "/"},
  ...
]
```

Library auto-refreshes `msToken` from `Set-Cookie` headers + writes back to `session.json` between calls. Sessionid valid ~6 months.

## UA matching (important)

If you exported cookies from a Brave-mobile session, override config:

```python
from tiktokrapi import Client, config
MOBILE_UA = "Mozilla/5.0 (Linux; Android 6.0; ...) ..."
config.UA = MOBILE_UA
config.OS = "android"
config.DEVICE_PLATFORM = "web_mobile"
c = Client.from_session("session.json", ua=MOBILE_UA, device_id="<from cookies>")
```

Mismatched UA + cookies = signature rejection.

## Architecture

```
tiktokrapi/
├─ __init__.py     # Client (mixin composition + auto-warmup)
├─ config.py       # constants (UA, screen, OS, browser_*)
├─ exceptions.py   # typed errors (LoginRateLimited, SignatureError, ...)
├─ http.py         # curl_cffi wrapper, Set-Cookie msToken refresh, singleflight retry
├─ types.py        # Pydantic v2 models
├─ extractors.py   # raw JSON → models
├─ utils.py        # cookie loaders, URL helpers (%20-encoding)
├─ auth/
│  ├─ captcha.py   # AntiCaptchaSolver + slider OpenCV solver
│  ├─ cipher.py    # XOR cipher for login body (mix_mode=1)
│  ├─ imap_otp.py  # Gmail/IMAP OTP poller
│  └─ login.py     # Playwright-based login orchestrator
├─ signer/
│  ├─ worker.mjs   # Node JSON-RPC subprocess
│  ├─ xbogus.js    # iamatef X-Bogus standalone
│  └─ xgnarly/     # patched carcabot 5.1.3-ZTCA encoder
└─ mixins/
   ├─ auth.py      # session load/dump
   ├─ user.py      # user_detail, user_posts, user_reposts
   ├─ feed.py      # fyp, preload, related
   ├─ interact.py  # like/unlike, follow/unfollow, favorite/unfavorite
   ├─ comment.py   # list, publish, delete, like/unlike
   ├─ search.py    # general, users (WIP — needs more state)
   ├─ hashtag.py   # detail, videos
   ├─ music.py     # detail, videos
   └─ upload.py    # 7-step upload pipeline (untested)
```

## Status (verified live against TikTok 2026-05-07)

✅ Reads
- `user_detail` — full profile + stats
- `user_posts` — paginated video list

✅ Writes
- `like` / `unlike` — server status_code=0 confirmed
- `follow` / `unfollow` — works
- `favorite` / `unfavorite` — works

⚠️ Endpoints needing more session state
- `search` — returns 200 + empty body, needs `web_search_code` or session bootstrap

🟡 Built but not live-tested
- `comment` (publish/delete/like/list)
- `hashtag` / `music` endpoints
- `upload` (7-step TOS pipeline)

❌ Programmatic login
- Body XOR cipher reverse-engineered + tested ✓
- Ticket-guard headers (ECDSA P-256 + DPoP JWT) NOT implemented
- TikTok detects Playwright headless — current login.py works only with Brave-style fingerprint
- Recommend: manual cookie export → library handles rest for ~6 months

## Run tests

```bash
.venv/bin/python -m pytest tests/
# 19 passed
```

## License

MIT
