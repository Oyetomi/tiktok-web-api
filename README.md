# tiktokrapi

[![Python](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)](https://www.python.org/)
[![Node.js](https://img.shields.io/badge/node-20.19%2B-339933?logo=nodedotjs&logoColor=white)](https://nodejs.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](#license)
[![Lint: Ruff](https://img.shields.io/badge/lint-ruff-261230?logo=ruff&logoColor=white)](https://github.com/astral-sh/ruff)

Unofficial TikTok web API client for Python, in the style of [instagrapi](https://github.com/subzeroid/instagrapi).

`tiktokrapi` talks to the same endpoints as tiktok.com. It returns typed Pydantic models, persists sessions to a single settings file, and covers users, videos, comments, search, hashtags, sounds, direct messages, and uploads. Requests go out over plain HTTP through `curl_cffi`, with a small Node.js subprocess for URL signing, so no browser is needed at runtime.

Web API automation is fragile: TikTok can change endpoints, signatures, and rate limits at any time. This project is best suited to testing, research, and controlled automation of accounts you own. Where TikTok's [official APIs](https://developers.tiktok.com/) cover your use case, prefer them.

**Contents:** [Installation](#installation) · [Quick Start](#quick-start) · [Logging In](#logging-in) · [Session Persistence](#session-persistence) · [Typical Tasks](#typical-tasks) · [Command Line](#command-line) · [API Reference](#api-reference) · [Errors](#error-handling) · [Configuration](#configuration) · [Status](#live-verification-status) · [Development](#development)

## Features

* Anonymous reads with no login or configuration
* Login by QR code, password, email code, or an already logged-in Chrome/Brave session
* Email 2FA through a callback or an IMAP inbox poller
* One `settings.json` per account, holding cookies, device profile, and signing keys
* Typed `User`, `Video`, `Comment`, and `Music` models
* `iter_*` methods that handle pagination for you
* Accepts `@username`, `#hashtag`, full video URLs, and `vm.tiktok.com` short links
* MP4 and MP3 downloads
* Video upload with visibility, scheduling, and comment/duet/stitch controls
* Likes, follows, favorites, comments, and direct messages
* Per-client proxy, locale, device profile, and request pacing
* Automatic `msToken` rotation, with one refresh and retry when a request is rejected
* A `tiktokrapi` command-line tool

## Installation

Requires **Python 3.10+** and **Node.js 20.19+** (or 22.7+). The package is not on PyPI, so install it from source:

```bash
git clone https://github.com/Oyetomi/tiktok-web-api.git
cd tiktok-web-api
pip install -e .
```

> [!IMPORTANT]
> **The signer implementations are not included in this repository.** Without them, creating a `Client` raises `SignerError: signer did not start`. Supply the two modules below before using the library.

| File in `tiktokrapi/signer/` | Format | Must export |
|---|---|---|
| `xbogus.js` | CommonJS | `module.exports = (queryString, userAgent) => string` |
| `xgnarly/encode.js` | ES module | `encode(queryString, body, userAgent, counters, { ubcode, sdkVersion }) => string` |

[`worker.mjs`](tiktokrapi/signer/worker.mjs) loads both files and shows exactly how they are called. To check your setup:

```python
from tiktokrapi.signer import Signer

print(Signer("Mozilla/5.0").sign("https://www.tiktok.com/api/test/?a=1"))
```

Optional extras:

| Extra | Adds | Needed for |
|---|---|---|
| `.[dev]` | pytest, ruff, mypy | Running tests and lint |
| `.[browser]` | Playwright | The standalone Playwright login in `tiktokrapi.auth.login` |
| `.[captcha]` | OpenCV, NumPy | The local slider helper in `tiktokrapi.auth.slider` |

`Client.login()` does not need any of these extras.

## Quick Start

```python
from tiktokrapi import Client

with Client() as cl:
    user = cl.user_detail(unique_id="khaby.lame")
    print(user.nickname, user.stats.follower_count)

    for video in cl.iter_user_posts("@khaby.lame", amount=10):
        print(video.created_at, video.stats.play_count, video.url)
```

## Logging In

You need a session to like, follow, comment, upload, send messages, or read your own account data.

### QR code (recommended)

Scan the image with the TikTok mobile app. No password or browser is involved.

```python
from tiktokrapi import Client

cl = Client()
cl.login_qr(save_qr_path="login_qr.png")
cl.dump_settings("settings.json")
```

### Username and password

```python
cl = Client()
cl.login(
    "you@example.com",
    "your-password",
    verification_code_handler=lambda _: input("Email code: "),
)
cl.dump_settings("settings.json")
```

By default, `login()` tries pure HTTP first. If TikTok rate-limits that attempt, it opens an installed Brave, Chrome, Chromium, or Edge. If a CAPTCHA appears, you complete it in the browser window. Use `method="http"` or `method="browser"` to force one path.

### Email code

```python
cl = Client()
cl.login_email_code("you@example.com", code_handler=lambda email: input(f"Code sent to {email}: "))
```

To read codes from an inbox automatically, pass an `IMAPOTPPoller` as `otp_poller` to `login()` or `login_email_code()`. For Gmail, use an [app password](https://myaccount.google.com/apppasswords).

```python
from tiktokrapi.auth.imap_otp import IMAPOTPPoller

poller = IMAPOTPPoller(email="you@gmail.com", password="your-app-password")
cl.login_email_code("you@gmail.com", otp_poller=poller)
```

### Existing browser session

Start Chrome or Brave with remote debugging, then log into TikTok in that window:

```bash
google-chrome --remote-debugging-port=9222 --user-data-dir="$HOME/.tiktokrapi-chrome"
```

```python
cl = Client.from_cdp(save_settings="settings.json")
```

## Session Persistence

Log in once, save the settings, and reuse them. This keeps the same cookies, device ID, and keys between runs.

```python
from tiktokrapi import Client

cl = Client.from_settings("settings.json")
print(cl.me().unique_id)
```

Rotated tokens are written back to the file automatically. Pass `persist=False` to leave it untouched.

`from_settings()` accepts three formats:

1. A `settings.json` written by `dump_settings()`
2. A Cookie-Editor or Playwright cookie export: `[{"name": "...", "value": "..."}]`
3. A flat cookie dictionary: `{"sessionid": "...", "msToken": "..."}`

> [!WARNING]
> `settings.json` gives full access to your account. It holds session cookies, a private key, and any proxy credentials in plain text. It is gitignored here; never commit or share it.

## Typical Tasks

The examples below assume `cl` is a `Client`. Those marked *login* need an authenticated session.

### Download a user's videos

```python
for video in cl.iter_user_posts("@khaby.lame", amount=5):
    path = cl.video_download(video.id, folder="downloads")
    print("saved", path)
```

`video_download()` also accepts full URLs and short links. For the sound on its own, use `cl.music_download(video.music.id, folder="downloads")`.

### Search videos and users

```python
for video in cl.iter_search_videos("street food", amount=25):
    print(video.author.unique_id, video.desc)

users, cursor, has_more = cl.search_users_typed("khaby", count=10)
```

### Browse a hashtag

```python
for video in cl.iter_hashtag_videos("#fyp", amount=50):
    print(video.url)
```

### Read comments and replies

```python
video = cl.video_info("https://www.tiktok.com/@khaby.lame/video/7721813467463978271")

for comment in cl.iter_comments(video.id, amount=50):
    print(comment.digg_count, comment.text)
    if comment.reply_comment_total:
        replies, cursor, has_more = cl.comment_replies(video.id, comment.cid)
```

### Like, follow, and comment (*login*)

```python
cl.like(video.id)
cl.follow(user_id=video.author.id, sec_user_id=video.author.sec_uid)

result = cl.comment(video.id, "Great video!")
if result.get("status_code") != 0:
    print("TikTok rejected the comment:", result)
```

Action methods return TikTok's raw JSON. A rejected action usually does not raise, so check that `status_code` is `0`.

### Upload a video (*login*)

```python
cl.upload(
    "clip.mp4",
    caption="Posted from Python",
    visibility=2,          # 0 = public, 1 = friends, 2 = private
    allow_duet=False,
)
```

To schedule a post, set `schedule_time` to a delay in seconds, from 900 (15 minutes) to 864000 (10 days). Scheduled posts cannot be private. Captions are limited to 2,200 characters. Pass `text_extra` to describe hashtags and mentions.

### Read and send direct messages (*login*)

```python
inbox = cl.direct_inbox()
messages = [m for page in inbox.inboxes for m in page.messages]

for message in messages:
    print(message.sender, message.text)

if messages:
    cl.direct_send(
        messages[0].conversation_id,
        "Hello from tiktokrapi",
        conversation_short_id=messages[0].conversation_short_id,
    )
```

## Command Line

```bash
tiktokrapi login-qr                         # scan a QR code, save settings.json
tiktokrapi me                               # your profile as JSON
tiktokrapi user khaby.lame --posts 5        # profile and latest posts
tiktokrapi search "street food" --count 10  # search videos
tiktokrapi search khaby --users             # search accounts
tiktokrapi download <id-or-url> --out .     # save an MP4
tiktokrapi music <music-id> --out .         # save an MP3
```

`user` and `search` accept `--json`. The global options go before the command:

```bash
tiktokrapi --settings account1.json --proxy http://user:pass@host:port me
```

## API Reference

Unless noted, list methods return `(items, next_cursor, has_more)`. Pass `next_cursor` back as `cursor` to get the next page. The `iter_*` methods do this for you; `amount=0` means no limit.

<details>
<summary><b>Session and account</b></summary>

| Method | Description |
|---|---|
| `login(username, password)` | Password login over HTTP, with browser fallback |
| `login_qr()` | QR login; waits until the scan is confirmed |
| `start_qr_login()` | Get a QR challenge to display yourself |
| `login_email_code(email)` | Passwordless login with an emailed code |
| `me()` | Your own profile as a `User` |
| `account_info()` | Raw account details |
| `account_settings()` | Raw account settings |
| `notifications()` | Raw notifications |
| `dump_settings(path)` / `load_settings(path)` | Save or load the full client state |
| `get_settings()` / `set_settings(settings)` | The same, as a dictionary |
| `dump_session(path)` / `load_session(path)` | Save or load cookies only |

Constructors: `Client()`, `Client.from_settings(path)`, `Client.from_session(path)`, `Client.from_cdp()`.

</details>

<details>
<summary><b>Users</b></summary>

Methods that take `sec_uid` also accept `@username`, except `user_detail()`, which has a separate `unique_id` argument.

| Method | Description |
|---|---|
| `user_detail(unique_id=..., sec_uid=...)` | Profile as a `User`; pass either argument |
| `user_id_from_username(username)` | Numeric user ID |
| `user_sec_uid(username)` | `sec_uid`, cached per client |
| `user_posts(sec_uid)` / `iter_user_posts(sec_uid)` | Posted videos |
| `user_reposts(sec_uid)` | Reposted videos |
| `user_liked(sec_uid)` | Liked videos, if public or your own |
| `user_saved()` | Your saved videos |
| `user_playlists(sec_uid)` | Raw playlist data |
| `user_followers(sec_uid)` / `user_following(sec_uid)` | Returns `(users, min_cursor, max_cursor, has_more)` |

</details>

<details>
<summary><b>Videos and feeds</b></summary>

| Method | Description |
|---|---|
| `video_info(id_or_url)` | Full metadata as a `Video` |
| `video_download(id_or_url, folder)` | Save the MP4 and return its path |
| `resolve_video_id(id_or_url)` | Numeric ID from a URL or short link |
| `fyp()` | For You feed, as a list of videos |
| `following_feed()` | Following feed, as a list of videos (*login*) |
| `related(video_id)` | Related videos, as a list |
| `preload()` | Preloaded feed items, as a list |

</details>

<details>
<summary><b>Search, hashtags, and sounds</b></summary>

| Method | Description |
|---|---|
| `search_videos(keyword)` / `iter_search_videos(keyword)` | Video search |
| `search_users_typed(keyword)` | User search |
| `search(keyword)` / `search_users(keyword)` | Raw JSON results |
| `hashtag_detail(name)` | Raw hashtag data |
| `hashtag_videos(name_or_id)` / `iter_hashtag_videos(name_or_id)` | Videos for a hashtag |
| `music_info(music_id)` | Sound metadata as a `Music` |
| `music_detail(music_id)` | Raw sound data |
| `music_videos(music_id)` / `iter_music_videos(music_id)` | Videos using a sound |
| `music_download(music_id, folder)` | Save the MP3 and return its path |

</details>

<details>
<summary><b>Interactions and comments</b></summary>

| Method | Description |
|---|---|
| `like(video_id)` / `unlike(video_id)` | Like or unlike a video |
| `favorite(video_id, sec_uid=...)` / `unfavorite(video_id, sec_uid=...)` | Save or unsave a video |
| `follow(user_id=..., sec_user_id=...)` / `unfollow(user_id=..., sec_user_id=...)` | Follow or unfollow a user |
| `comments(video_id)` / `iter_comments(video_id)` | Comments on a video |
| `comment_replies(video_id, comment_id)` | Replies to a comment |
| `comment(video_id, text)` | Post a comment |
| `comment_delete(cid=..., aweme_id=...)` | Delete a comment |
| `comment_like(cid=..., aweme_id=...)` / `comment_unlike(cid=..., aweme_id=...)` | Like or unlike a comment |

`aweme_id` is TikTok's internal name for a video ID.

</details>

<details>
<summary><b>Uploads and direct messages</b></summary>

| Method | Description |
|---|---|
| `upload(video_path, caption)` | Upload and publish a video |
| `visibility(video_id, visibility=...)` | Change who can see a video |
| `delete_video(video_id)` | Delete one of your videos |
| `direct_inbox()` | Decoded inbox |
| `direct_messages(conversation_id, conversation_short_id=...)` | Messages in a conversation |
| `direct_send(conversation_id, text, conversation_short_id=...)` | Send a text message |
| `direct_relations()` | Raw contact suggestions |
| `direct_inbox_raw(protobuf_body)` | Send a raw protobuf inbox request |

</details>

Models are defined in [`types.py`](tiktokrapi/types.py). `User` and `Video` have a `url` property, and `Video.created_at` is a timezone-aware `datetime`.

## Error Handling

All library errors inherit from `TikTokError`:

```python
from tiktokrapi.exceptions import AuthError, NotFound, RateLimited, TikTokError

try:
    user = cl.user_detail(unique_id="some_user")
except NotFound:
    print("No such user")
except RateLimited:
    print("Slow down and try again later")
except AuthError:
    print("Session expired; log in again")
except TikTokError as e:
    print("Request failed:", e)
```

| Exception | Raised when |
|---|---|
| `AuthError` | The session is missing, expired, or refused (HTTP 401/403) |
| `RateLimited` | TikTok returned HTTP 429 |
| `SignatureError` | The response was still empty after a token refresh and retry |
| `NotFound` | The user, video, sound, or hashtag does not exist |
| `InvalidResponse` | The response was malformed or missing expected data |
| `CaptchaRequired` | TikTok asked for a CAPTCHA during login |
| `LoginError` | Login failed; see the subclasses `WrongCredentials`, `LoginRateLimited`, `AccountLocked`, and `OTPError` |
| `UploadError` | An upload step failed or an option was invalid |
| `SignerError` | Node.js or the signer files are missing, or the signer crashed |

## Configuration

Each client has its own cookies, device profile, proxy, and pacing, so you can run several accounts in one process.

```python
from tiktokrapi import Client, DeviceProfile

cl = Client(
    device=DeviceProfile.mobile_android(),   # default: DeviceProfile.desktop_mac()
    proxy="http://user:pass@host:port",
    delay_range=(1.0, 2.5),                  # random pause between API requests, in seconds
)
cl.set_locale("en-GB", region="GB", tz_name="Europe/London")
```

There is no delay by default. Set `delay_range` for anything beyond a few requests.

## How It Works

```
tiktokrapi/
├── __init__.py      Client: combines the mixins and manages setup
├── http.py          curl_cffi session, token rotation, retry, pacing
├── settings.py      DeviceProfile and ClientSettings
├── types.py         Pydantic models
├── extractors.py    Raw JSON to models
├── im_proto.py      Protobuf encoding for direct messages
├── exceptions.py    Error hierarchy
├── cli.py           Command-line tool
├── auth/            QR, password, email-code, and browser login
├── signer/          Python bridge to the Node.js signing process
└── mixins/          One module per API area (user, feed, search, ...)
```

Each API call is built from the device profile, signed with `X-Bogus` and `X-Gnarly` by a long-running Node.js process, and sent with a Chrome TLS fingerprint. If TikTok answers with an empty body, the client refreshes its `msToken` and retries once.

## Live Verification Status

Last checked against TikTok on **2026-12-29**.

| Area | Verified live |
|---|---|
| Session | `login_qr`, settings save and load, `account_info`, `account_settings`, `notifications` |
| Users | `user_detail`, `user_posts`, `user_reposts`, `user_liked`, `user_playlists`, `user_followers`, `user_following` |
| Videos | `fyp`, `related`, `video_info`, `video_download` |
| Discovery | `search`, `search_videos`, `search_users`, `search_users_typed`, `hashtag_detail`, `hashtag_videos`, `music_detail`, `music_videos`, `music_download` |
| Comments | `comments`, `comment_replies`, `comment`, `comment_like`, `comment_unlike`, `comment_delete` |
| Actions | `like`, `unlike`, `follow`, `unfollow`, `favorite`, `unfavorite`, `upload`, `delete_video` |
| Messages | `direct_inbox` |

**Not yet confirmed end to end:** password login (TikTok's login gateway accepts the request, but a full login is unconfirmed), `login_email_code`, `direct_send`, `direct_messages`, `direct_relations`, `visibility`, `user_saved`, `following_feed`, and `preload`.

## Development

```bash
pip install -e ".[dev]"
pytest tests/
ruff check tiktokrapi/ tests/
```

Issues and pull requests are welcome. When reporting a bug, include the method you called and the full exception, and remove any cookies, tokens, or account details first.

## Disclaimer

This project is not affiliated with, endorsed by, or sponsored by TikTok or ByteDance. Automated access may breach TikTok's Terms of Service and can lead to rate limits or account suspension. You are responsible for how you use it, including respecting privacy, copyright, and local law.

## License

Distributed under the MIT License.
