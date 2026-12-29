# tiktokrapi

Modern `instagrapi`-style TikTok web API client for Python.

Pure Python (`curl_cffi` + `cryptography` ECDSA P-256 TicketGuard) + lightweight persistent Node.js subprocess for `X-Bogus` / `X-Gnarly` (GET + POST body) signing. No Chromium required at runtime.

## Quick start

```python
from tiktokrapi import Client, DeviceProfile

# 1. Anonymous reads work with zero config (accepts @username, sec_uid, #hashtag, or short links)
with Client() as cl:
    user = cl.user_detail(unique_id="khaby.lame")
    for v in cl.iter_user_posts("@khaby.lame", amount=10):
        print(v.id, v.desc[:40])
    mp4_path = cl.video_download(f"https://www.tiktok.com/@khaby.lame/video/{v.id}", folder="./downloads")
    mp3_path = cl.music_download(v.music.id, folder="./downloads")
    videos, _, _ = cl.search_videos("cats", count=10)
    users, _, _ = cl.search_users_typed("khaby", count=10)
    hvids, _, _ = cl.hashtag_videos("#fyp", count=10)

# 2. Seamless pure-HTTP QR login (zero password cooldown, zero CAPTCHA, zero browser)
cl = Client(delay_range=(1.0, 2.5))
cl.login_qr(save_qr_path="login_qr.png")  # scan with TikTok mobile app
cl.dump_settings("settings.json")

# Or password / email-code / CDP browser login:
# cl.login("you@example.com", "your-password")          # pure HTTP + auto real-Chrome/Brave fallback
# cl.login_email_code("you@example.com", code_handler=...)
# cl = Client.from_cdp(save_settings="settings.json")

# 3. Reuse saved session + device profile + TicketGuard keypair
cl = Client.from_settings("settings.json")  # also loads Cookie-Editor session.json
me = cl.me()
saved, _, _ = cl.user_saved(count=20)
inbox = cl.direct_inbox()
cl.like(videos[0].id)
cl.follow(user_id=user.id, sec_user_id=user.sec_uid)
cl.comment(videos[0].id, "great")
```

## CLI

```bash
tiktokrapi login-qr                       # scan QR -> saves settings.json
tiktokrapi me                             # print logged-in profile JSON
tiktokrapi user khaby.lame --posts 5      # profile + latest 5 posts
tiktokrapi download <id-or-url> --out .   # download MP4 (supports vm.tiktok.com links)
tiktokrapi music <music_id> --out .       # download sound MP3
tiktokrapi search cats --count 10         # search videos (add --users for accounts)
```

## Install

Python >= 3.10, Node.js >= 18 (for the signer subprocess).

```bash
pip install -e .
```

Optional extras:
- `pip install -e ".[dev]"` — `pytest`, `ruff`, `mypy`
- `pip install -e ".[browser]"` — Playwright for browser-assisted login fallback
- `pip install -e ".[captcha]"` — OpenCV for local slider solver

## Per-client settings & device profiles

No global config mutation required — each `Client` owns its own `DeviceProfile`, `TicketGuard` ECDSA P-256 keypair, cookies, proxy, and pacing:

```python
from tiktokrapi import Client, DeviceProfile

cl = Client(
    device=DeviceProfile.mobile_android(),
    proxy="http://user:pass@host:port",
    delay_range=(0.8, 2.0),
)
cl.set_locale("en-US", region="US", tz_name="America/New_York")
cl.dump_settings("account1.json")
```

`Client.from_settings("...")` and `Client.from_session("...")` accept:
1. Unified `tiktokrapi` `settings.json` (cookies + device + `device_id` + `TicketGuard` keypair)
2. Cookie-Editor / Playwright JSON arrays (`[{"name": ..., "value": ...}, ...]`)
3. Flat cookie dicts (`{"sessionid": "...", "msToken": "..."}`)

`msToken` is auto-refreshed from `Set-Cookie` headers (and via singleflight `/foryou` warmup on token-reject) and persisted atomically.

## Architecture

```
tiktokrapi/
├─ __init__.py       # Client (mixin composition, auto-warmup, per-client settings)
├─ settings.py       # DeviceProfile & ClientSettings (atomic dump/load)
├─ config.py         # default constants
├─ exceptions.py     # typed errors (AuthError, SignatureError, RateLimited, OTPError, ...)
├─ http.py           # curl_cffi wrapper, Set-Cookie msToken rotation, singleflight refresh, pacing
├─ types.py          # Pydantic v2 models (User, Video, Comment, Music, Hashtag, ...)
├─ extractors.py     # raw JSON → typed models (normalized across web + comment payloads)
├─ utils.py          # session loaders, URL helpers, extract_video_id
├─ auth/
│  ├─ ticketguard.py # ECDSA P-256 TicketGuard (65-byte raw pubkey, ASN.1 DER req_sign)
│  ├─ http_login.py  # pure-HTTP regional passport discovery, login, IDV 2FA challenge/replay
│  ├─ cipher.py      # XOR 0x05 login body cipher (mix_mode=1)
│  ├─ captcha.py     # optional solver interface
│  ├─ imap_otp.py    # Gmail/IMAP OTP poller
│  └─ login.py       # Playwright browser-assisted fallback
├─ signer/
│  ├─ __init__.py    # thread-safe JSON-RPC bridge to Node worker
│  ├─ worker.mjs     # persistent Node signer (X-Bogus + X-Gnarly with POST body support)
│  └─ ...            # X-Bogus & X-Gnarly implementation (private mirror)
└─ mixins/
   ├─ auth.py        # login, get_settings/set_settings/dump_settings/load_settings
   ├─ user.py        # user_detail, user_posts, user_reposts, user_liked, user_followers/following, user_playlists, notifications, account_settings
   ├─ feed.py        # fyp, preload, related, video_info, video_download
   ├─ interact.py    # like/unlike, follow/unfollow, favorite/unfavorite
   ├─ comment.py     # comments, comment_replies, comment, comment_delete, comment_like/unlike
   ├─ direct.py      # direct_relations, direct_inbox_raw
   ├─ search.py      # search, search_users
   ├─ hashtag.py     # hashtag_detail, hashtag_videos
   ├─ music.py       # music_detail, music_videos
   └─ upload.py      # 7-step TOS upload pipeline, delete_video, visibility
```

## Live verification status (2026-12-29)

Verified live against TikTok:
- **Login & Session:** `login_qr` (pure HTTP `new -> scanned -> confirmed`, 22 cookies, `sessionid=True`), `dump_settings` / `from_settings`, `account_info`, `account_settings`, `notifications`, `/passport/web/region/` (`tt-ticket-guard-result: 0`), and pure-HTTP `/passport/web/user/login/` gateway acceptance.
- **Reads (20):** `user_detail`, `user_posts`, `user_reposts`, `user_liked`, `user_playlists`, `user_followers`, `user_following`, `fyp`, `related`, `video_info` (ID or URL), `video_download` (MP4 `ftyp` verified), `comments`, `comment_replies`, `hashtag_detail`, `hashtag_videos`, `music_detail`, `music_videos`, `search`, `search_users`.
- **Writes & Upload:** `like`, `unlike`, `follow`, `unfollow`, `favorite`, `unfavorite`, `comment`, `comment_like`, `comment_unlike`, `comment_delete`, `upload` (full 7-step TOS AWS-SigV4 + TikTok Studio publish), and `delete_video` — all `status_code=0`.
- **Direct Messages (Protobuf IM):** `direct_inbox` (`im-api-sg.tiktok.com/v1/message/get_by_user_combo`, `cmd=204`, `status=0`, `error_desc='OK'`, 2 inboxes decoded).
- **Implemented, not yet live-exercised on a live conversation/code:** `direct_send`, `direct_messages`, `visibility`, `login_email_code`.

## Run tests & lint

```bash
.venv/bin/python -m pytest -v tests/
.venv/bin/ruff check tiktokrapi/ tests/
```

## License

MIT
