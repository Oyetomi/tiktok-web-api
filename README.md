# tiktokrapi

[![Python](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](#license)
[![Lint: Ruff](https://img.shields.io/badge/lint-ruff-261230?logo=ruff&logoColor=white)](https://github.com/astral-sh/ruff)
[![Visitors](https://raw.githubusercontent.com/Oyetomi/tiktok-web-api/stats/visitors.svg)](https://github.com/Oyetomi/tiktok-web-api/tree/stats)
[![Downloads](https://raw.githubusercontent.com/Oyetomi/tiktok-web-api/stats/downloads.svg)](https://pypistats.org/packages/tiktokrapi)

**Read TikTok from Python, your terminal, or your browser. No login, no browser automation, no API key.**

`tiktokrapi` is an unofficial client, in the style of [instagrapi](https://github.com/subzeroid/instagrapi). It looks up profiles, videos, comments, search, hashtags, sounds, and effects, follows LIVE streams as they happen, downloads videos and photos, and reports on how a creator or your own account is doing. It talks to the same endpoints as tiktok.com and returns typed Pydantic models. Requests are signed in pure Python, so neither a browser nor Node.js is needed.

It can also like, comment, post, and send messages. **Those actions are experimental:** TikTok sometimes answers "OK" without doing anything, and it can lock an account that acts through a script. See [what has been confirmed](#live-verification-status).

TikTok can change its endpoints, signatures, and rate limits at any time, so expect things to break now and then. Where TikTok's [official APIs](https://developers.tiktok.com/) cover your use case, prefer them.

**Contents:** [Installation](#installation) · [Quick Start](#quick-start) · [Logging In](#logging-in) · [Session Persistence](#session-persistence) · [Typical Tasks](#typical-tasks) · [Web App](#web-app) · [Command Line](#command-line) · [API Reference](#api-reference) · [Errors](#error-handling) · [Configuration](#configuration) · [Async](#async-client) · [Plugins](#plugins) · [Status](#live-verification-status) · [Development](#development)

[![The creator report for @duolingo in the web app: typical views, breakouts, a chart of every post, and the covers of the posts that took off](https://raw.githubusercontent.com/Oyetomi/tiktok-web-api/main/docs/app-creator.webp)](#web-app)

<p align="center"><em><code>tiktokrapi app</code>: creator reports and LIVE in your browser, with no login. <a href="https://oyetomi.github.io/tiktok-web-api/"><b>Try the demo</b></a> or <a href="#web-app">read more</a>.</em></p>

## Features

### Read TikTok

* Anonymous reads with no login or configuration
* Typed `User`, `Video`, `Comment`, `Music`, `HashtagDetail`, `Playlist`, `ExploreCategory`, `SearchSuggestion`, and `LiveRoom` models with defensive coercion
* Explore categories and feeds, playlists, effects, and search autocomplete
* Accepts `@username`, `#hashtag`, full video URLs, and `vm.tiktok.com` short links
* Atomic streaming video, sound, and photo-carousel downloads, plus batch downloads with `--archive`
* Subtitles and plain-text transcripts
* `iter_*` auto-paginators with stuck-cursor and deduplication guards
* Automatic fallbacks for `user_detail()`, `video_info()`, and `user_posts()` when TikTok refuses the usual request

### Follow a LIVE

* Chat, gifts, likes, follows, and viewer numbers as they happen, with simple event handlers
* Reconnects by itself, fetches what was missed, and tells you when the LIVE ends

### App and command line

* `tiktokrapi app`: creator reports and a LIVE view in your browser ([try the demo](https://oyetomi.github.io/tiktok-web-api/))
* A full `tiktokrapi` command-line tool for browsing, batch downloads, and `doctor`, with `--json` output

### Your own account

* Login by QR code, password, email code, `sessionid`, or an already logged-in Chrome/Brave session, with email 2FA
* TikTok Studio analytics for your account and posts
* Notifications, saved posts, collections, follow requests, and blocked accounts
* Direct messages as they arrive
* One `settings.json` per account, holding cookies, device profile, and signing keys

### Actions (experimental)

TikTok may ignore these or restrict the account, so try them on a spare one first.

* Video upload with hashtags, mentions, visibility, scheduling, and comment/duet/stitch controls
* Photo posts of up to 35 pictures, with a title, cover, and sound
* Likes, follows, favorites, and comments, with a check that tells you when TikTok [quietly drops one](#live-verification-status)
* Built-in [pauses and limits](#action-limits) that stop at the first warning from TikTok
* Sending direct messages, reacting, and unsending
* The private/public switch, blocking, and answering follow requests

### Under the hood

* Native `AsyncClient` powered by `curl_cffi.requests.AsyncSession`
* Proxy pools, 429/5xx/network retries, request pacing, locale, and device profiles (Mac, Windows, Linux, Android, iOS)
* Automatic `msToken` rotation, with one refresh and retry when a request is rejected
* Plugins, pluggable session storage, centralized `handle_exception` recovery, and `HttpSigner` for remote signing
* Composable `client.services` (`users`, `feeds`, `comments`, `interact`, `search`, `hashtags`, `music`, `direct`, `live`, `analytics`, `account`) backed by shared Sans-I/O `endpoints/`

## Installation

Requires **Python 3.10+**.

```bash
pip install tiktokrapi
```

For the newest changes that aren't released yet:

```bash
pip install git+https://github.com/Oyetomi/tiktok-web-api
```

Signing (`X-Bogus` + `X-Gnarly`) is built in using pure Python (`tiktokrapi.signer.Signer`) — no Node.js runtime or external JS bundles are needed. To swap in a custom signer, pass `Client(signer=...)`, use `HttpSigner` for a remote signing service, or use `NodeSigner` with your own JS modules.

To check your setup:

```python
from tiktokrapi.signer import Signer

print(Signer("Mozilla/5.0").sign("https://www.tiktok.com/api/test/?a=1"))
```

Optional extras:

| Extra | Adds | Needed for |
|---|---|---|
| `tiktokrapi[dev]` | pytest, ruff, mypy | Running tests and lint |
| `tiktokrapi[browser]` | Playwright | The standalone Playwright login in `tiktokrapi.auth.login` |
| `tiktokrapi[captcha]` | OpenCV, NumPy | The local slider helper in `tiktokrapi.auth.slider` |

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

### Session ID

If you already have a `sessionid` cookie from tiktok.com:

```python
cl = Client()
cl.login_by_sessionid("your-sessionid")
```

This checks the session and raises `AuthError` if TikTok refuses it.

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

### Download a photo carousel

```python
paths = cl.photo_download("https://www.tiktok.com/@user/photo/1234567890", folder="downloads", include_audio=True)
```

Slides are saved in order inside a folder named after the post ID. `video.is_photo` tells you whether a post is a carousel.

### Get a transcript

```python
text = cl.video_transcript("https://www.tiktok.com/@user/video/1234567890", language="eng")
```

This uses TikTok's own subtitles and raises `NotFound` if the video has none. If the requested language is missing, the first available one is used. For timestamps, `video_subtitles()` returns `(language, webvtt_text)`.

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

### Look up an effect

```python
effect = cl.effect_info("https://www.tiktok.com/effect/Green-Screen-321729")
print(effect.name, effect.view_count, effect.creator)

for video in cl.iter_effect_videos(effect.id, amount=20):
    print(video.url)
```

To find the effects a post uses, look at `cl.video_info(link).effects`. Videos that come from lists leave it empty, because TikTok doesn't say there which video used what. `effect.creator` is `None` for TikTok's own effects.

### Browse Explore and playlists

```python
for category in cl.explore_categories():
    print(category.type, category.name)

videos, has_more = cl.explore("Comedy", count=16)

for playlist in cl.iter_user_playlists("@zachking"):
    print(playlist.id, playlist.name, playlist.video_count)
    for video in cl.iter_playlist_videos(playlist.id, amount=5):
        print("  ", video.url)
```

### Follow a LIVE stream

Register a function for each kind of event, then call `run()`:

```python
live = cl.live_listener("gbnews")

@live.on("chat")
def show(event):
    print(event.user.username, event.chat.content)

@live.on("gift")
def thank(event):
    print(f"{event.user.nickname} sent {event.gift.name} x{event.gift.repeat_count}")

ended = live.run()  # True when the LIVE ended, False after live.stop() or a limit
```

| Kind | When | Details in |
|---|---|---|
| `chat` | Someone wrote a message | `event.chat` |
| `gift` | A gift was sent; runs once per gift, when any combo is finished | `event.gift` |
| `like`, `join`, `follow`, `share` | A viewer did that | `event.like`, `event.member`, `event.social` |
| `viewers` | The viewer count changed | `event.room_user_seq` |
| `pause`, `resume`, `end` | The LIVE was paused, came back, or ended | `event.control` |
| `other`, `all` | Anything not listed above; every event | `event.method` |
| `reconnect` | The connection dropped and is being reopened | The function gets a `LiveReconnect` (`attempt`, `delay`, `error`) |

To loop over the events yourself, use `stream_live_events()`. `event.kind` holds the names above:

```python
for event in cl.stream_live_events("gbnews", duration_s=60):
    if event.kind == "chat":
        print(event.user.username, event.chat.content)
    elif event.ended:
        print("The LIVE is over")
```

> [!NOTE]
> TikTok reports a combo gift such as a Rose more than once. When you loop over events, count only those where `event.gift.is_final` is true.

Both reconnect on their own when the connection drops. TikTok then sends what was missed, up to about the last 50 seconds. They raise `NotLive` if there is no LIVE to follow, and `LiveDisconnected` after `max_reconnects` failed attempts in a row (default 10; `0` never reconnects, `None` never gives up). Set `max_events` or `duration_s` to stop early.

### Read comments and replies

```python
video = cl.video_info("https://www.tiktok.com/@khaby.lame/video/7721813467463978271")

for comment in cl.iter_comments(video.id, amount=50):
    print(comment.digg_count, comment.text)
    if comment.reply_comment_total:
        replies, cursor, has_more = cl.comment_replies(video.id, comment.cid)
```

### Like, follow, and comment (*login*, experimental)

```python
cl.like(video.id)
cl.follow("@khaby.lame", check=True)

cl.comment(video.id, "Great video!", check=True)
```

Action methods return TikTok's raw JSON. By default a rejected action does not raise, so either check that `status_code` is `0` or pass `check=True` to raise `ActionBlocked`.

TikTok can also answer "OK" and quietly drop the action. With `check=True`, `follow`, `unfollow`, `like`, `unlike`, and `comment` raise `ActionBlocked` when that happens. The commands always check.

Actions wait 30 to 90 seconds for each other, so a script that likes five videos takes a few minutes. See [Action limits](#action-limits).

> [!WARNING]
> **Actions can cost you your account.** After one like, one favorite, and one comment sent through the library, TikTok ended the login, and its app warned that the account may be at risk and asked for a new password. [Action limits](#action-limits) lower that risk but do not remove it, so only try actions on an account you can afford to lose.

### Upload a video (*login*)

```python
cl.upload(
    "clip.mp4",
    caption="Posted from Python #coding",
    auto_tags=True,        # link the #hashtags and @mentions in the caption
    visibility=2,          # 0 = public, 1 = friends, 2 = private
    allow_duet=False,
)
```

To schedule a post, set `schedule_time` to a delay in seconds, from 900 (15 minutes) to 864000 (10 days). Scheduled posts cannot be private. Captions are limited to 2,200 characters. To describe hashtags and mentions yourself, pass `text_extra` instead of `auto_tags`.

### Post photos (*login*)

```python
cl.photo_upload(
    ["one.jpg", "two.png", "three.webp"],   # 1 to 35 photos, up to 50 MB each
    "Weekend in Lagos #travel",
    title="Three days, three photos",
    cover=1,                                # the second photo
    music="7016547803243022337",            # a sound ID (optional)
    auto_tags=True,
    visibility=2,                           # 0 = public, 1 = friends, 2 = only you
)
```

### Manage who can follow you (*login*)

```python
cl.set_private(True)                        # False to go public again

for user in cl.iter_follow_requests():
    cl.accept_follow_request(user.id)       # or decline_follow_request

cl.block("@spammer")                        # unblock to undo
```

These return TikTok's raw reply. Pass `check=True` to raise `ActionBlocked` when TikTok refuses the change.

### See how your posts are doing (*login*)

```python
stats = cl.account_analytics(days=28)      # 7, 28, 60, or 365
print(stats.followers, stats.views.total)
for day in stats.views.points:             # oldest first, ending yesterday (UTC)
    print(day.time.date(), day.value)      # None while TikTok is still counting

post = cl.video_analytics("<link to your post>")
print(post.average_watch_seconds, post.finish_rate)
for source in post.traffic_sources:
    print(f"{source.name}: {source.share:.0%}")
```

TikTok leaves out some figures, for example follower ages on small accounts. Those come back empty, and `unavailable` says why, such as `{"follower_ages": "not_ready"}`. Analytics only work for your own posts; anyone else's raise `NotFound`.

### Read and send direct messages (*login*)

```python
inbox = cl.direct_inbox()
messages = [m for page in inbox.inboxes for m in page.messages]

for message in messages:
    print(message.sender, message.text)

if messages:
    chat = messages[0].conversation_id
    short_id = messages[0].conversation_short_id

    cl.direct_send(chat, "Hello from tiktokrapi", conversation_short_id=short_id, check=True)
    cl.direct_share(chat, video, conversation_short_id=short_id, check=True)
    cl.direct_send_photo(chat, "photo.jpg", conversation_short_id=short_id, check=True)
```

TikTok can accept a message and still not deliver it, for example when the other person only takes messages from friends. `check=True` raises `ActionBlocked` with the reason. Without it, look at `send_result.refused` and `send_result.refusal` on the reply.

TikTok also limits accounts that send automated messages, and may then refuse everything they send, even plain text.

### Receive direct messages live (*login*)

Register a function for each kind of event, then call `run()`:

```python
bot = cl.direct_listener()

@bot.on("text")
def answer(event):
    print(event.sender, event.text)
    if event.text == "ping":
        cl.direct_send(event.conversation_id, "pong", conversation_short_id=event.conversation_short_id)

bot.run()  # until bot.stop() or a limit
```

| Kind | When | Details in |
|---|---|---|
| `message` | Any new message | `event.message`, `event.is_request` |
| `text`, `post`, `picture`, `other` | A new message of that kind | `event.text`, `event.message.post_id` |
| `reaction` | Someone added or removed a reaction | `event.reactions` (everyone's reactions now), `event.message_id` |
| `unsent` | A message was unsent | `event.message_id` |
| `typing` | Someone is typing | `event.sender` |
| `all` | Every event above | `event.kind` |
| `reconnect` | The connection dropped and is being reopened | The function gets a `LiveReconnect` (`attempt`, `delay`, `error`) |

What you send yourself, here or in the app, is left out unless you pass `include_own=True`. To loop over events instead, use `stream_direct_events()`, which takes the same options.

When the connection drops, it is reopened and the messages you missed are fetched. If it can't be restored after 10 tries in a row (`max_reconnects`), `MessagesDisconnected` is raised.

## Web App

```bash
tiktokrapi app
```

This opens a page in your browser. It runs on your own computer, and nothing else has to be installed. To look around first, [try the demo](https://oyetomi.github.io/tiktok-web-api/): it's the same app with saved examples.

* **Creators:** type a username to see how their latest 60 posts did. It starts with what stands out, in a few sentences, then shows the posts that took off, how people reacted, when the creator posts, and which times, lengths, sounds, and hashtags go with more views. You can put two creators side by side, or save a report as a picture.
* **LIVE:** type a username to follow a LIVE, with viewers, chat, and gifts on one timeline.

![The LIVE screen: viewers, chat, and gifts on one timeline, with the chat and top gifters below](https://raw.githubusercontent.com/Oyetomi/tiktok-web-api/main/docs/app-live.webp)

*The LIVE screen, with example data.*

How the numbers work:

* **Typical views** are the median of the posts that are at least two days old.
* **A breakout** is a post with at least three times the typical views.
* **Better or worse** is only shown when a rank test says luck is an unlikely explanation. It describes what happened together, not what caused it.

The app only reads public data. It never uses your login, and only this computer can open it. Pictures load straight from TikTok's servers. Use `--port 9000` to pick the port, or `--no-open` to keep the browser closed.

## Command Line

Run `tiktokrapi` on its own to see every command.

```bash
# Browse
tiktokrapi app                              # creator reports and LIVE in your browser
tiktokrapi user khaby.lame --posts 5        # a profile and its newest posts
tiktokrapi video <link>                     # details of a post
tiktokrapi comments <link> --replies        # comments with their first replies
tiktokrapi search "street food" --count 20  # find videos (--users, --live, or --suggest)
tiktokrapi hashtag streetfood               # videos for a hashtag
tiktokrapi effect <link>                    # an effect and the videos that use it
tiktokrapi fyp                              # the For You feed
tiktokrapi explore --category Comedy        # Explore feed (--categories lists all 21)
tiktokrapi live @gbnews                     # LIVE status and stream link (--search needs a login)
tiktokrapi live --watch @gbnews             # chat, gifts, and likes as they happen, until Ctrl-C
tiktokrapi playlist @zachking               # list a user's playlists (or pass a playlist ID for videos)
tiktokrapi followers khaby.lame --count 20  # also: following, liked, reposts, saved, following-feed, related

# Save & batch download
tiktokrapi download <link> --out videos     # a video as MP4
tiktokrapi download --user @khaby.lame --count 20 --out videos --archive seen.txt
tiktokrapi photo <link> --audio             # carousel photos and their sound
tiktokrapi music <id>                       # a sound as MP3 (add --videos to list posts)
tiktokrapi transcript <link>                # what is said (--vtt keeps the timestamps)

# Actions (requires login)
tiktokrapi like <link>                      # --undo to unlike (also: favorite, follow)
tiktokrapi comment <link> "Nice!"           # --reply-to <cid> for replies
tiktokrapi upload clip.mp4 --caption "Hi #fyp" --auto-tags --visibility private
tiktokrapi upload one.jpg two.jpg --title "Lagos" --sound <id>   # a photo post
tiktokrapi block spammer                    # --undo to unblock
tiktokrapi visibility <link> friends        # public | friends | private (also: delete <link>)
tiktokrapi dm list                          # conversations and their IDs
tiktokrapi dm send <conv_id> "Hi" --short-id 12345
tiktokrapi dm share <conv_id> <link> --short-id 12345            # send a post
tiktokrapi dm photo <conv_id> photo.jpg --short-id 12345         # send a picture

# Your account
tiktokrapi login                            # choose how to log in (qr, password, email, session, cdp)
tiktokrapi me                               # your profile
tiktokrapi inbox                            # recent direct messages
tiktokrapi dm watch                         # new messages as they arrive, until Ctrl-C
tiktokrapi notifications                    # likes, comments, and new followers (--counts for unread totals)
tiktokrapi analytics --days 28              # views, followers, and audience (or pass a link to one of your posts)
tiktokrapi collections                      # your collections (or @user, or a collection ID for its videos)
tiktokrapi follow-requests                  # people waiting for you (--accept <name>, --decline <name>)
tiktokrapi blocked                          # accounts you have blocked
tiktokrapi privacy private                  # or public: who can follow and watch you
tiktokrapi limits                           # how many actions are left, and any pause
tiktokrapi doctor --online                  # check Python, signer health, and session validity
```

`<link>` can be a full link, a `vm.tiktok.com` short link, or a post ID.

`login qr` draws the code in the terminal, so it also works over SSH. If the window is too small or colors are off, it saves a PNG instead. The session is saved to `settings.json`; use `--save <file>` to choose another file.

These options work with every command, before or after its name:

| Option | Effect |
|---|---|
| `--settings <file>` | Use another session file |
| `--proxy <url>` | Send requests through a proxy |
| `--no-color` | Plain text output (also set by the `NO_COLOR` variable) |
| `--debug` | Show the full error instead of a short explanation |

### Using it in scripts

* Every command accepts `--json` except `download`, `photo`, `transcript`, and `login`. `live --watch --json` prints one event per line.
* When output is piped, colors are off, links are never shortened, and `download`, `photo`, and `music` print only the saved paths.
* Progress and errors go to stderr. Failed commands exit with a non-zero status. That includes an action TikTok rejects and a batch download in which any video fails.

```bash
open "$(tiktokrapi download <link>)"
tiktokrapi search "street food" --json | jq -r '.[].url'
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
| `login_by_sessionid(sessionid)` | Log in with an existing `sessionid` cookie |
| `me()` | Your own profile as a `User` |
| `account_info()` | Raw account details |
| `account_settings()` | Raw account settings |
| `is_session_valid()` | Whether TikTok still accepts the session |
| `notifications()` | Raw recent likes, comments, and new followers; reading them clears their unread counts |
| `notification_counts()` | Raw unread counts per group; does not mark anything as read |
| `follow_requests()` / `iter_follow_requests()` | People waiting for you to accept their follow, on a private account; page with `max_time` |
| `accept_follow_request(user)` / `decline_follow_request(user)` | Answer a follow request, by `@username` or numeric user ID |
| `set_private(private=True)` | Make your account private, or public with `False` |
| `block(user)` / `unblock(user)` | Block or unblock a `@username` or `sec_uid` |
| `blocked_users()` / `iter_blocked_users()` | Accounts you have blocked; page with `offset` |
| `dump_settings(path)` / `load_settings(path)` | Save or load the full client state |
| `get_settings()` / `set_settings(settings)` | The same, as a dictionary |
| `dump_session(path)` / `load_session(path)` | Save or load cookies only |

Constructors: `Client()`, `Client.from_settings(path)`, `Client.from_session(path)`, `Client.from_cdp()`.

</details>

<details>
<summary><b>Users</b></summary>

Methods that take `sec_uid` also accept `@username`, except for `user_detail()`, which has a separate `unique_id` argument.

| Method | Description |
|---|---|
| `user_detail(unique_id=..., sec_uid=...)` | Profile as a `User`; pass either argument |
| `user_info_by_username(username)` | Alias for `user_detail(unique_id=...)` |
| `user_id_from_username(username)` | Numeric user ID |
| `user_sec_uid(username)` | `sec_uid`, cached per client |
| `user_posts(sec_uid)` / `iter_user_posts(sec_uid)` | Posted videos |
| `user_reposts(sec_uid)` / `iter_user_reposts(sec_uid)` | Reposted videos |
| `user_upvotes(user_id_or_username)` | Reposted videos from a second endpoint, which `user_reposts()` falls back to |
| `user_liked(sec_uid)` / `iter_user_liked(sec_uid)` | Liked videos, if public or your own |
| `user_saved()` / `iter_user_saved()` | Your saved videos (*login*) |
| `user_collections()` / `iter_user_collections()` | Your collections, private ones included (*login*); pass a `sec_uid` for someone's public ones |
| `collection_videos(collection_id)` / `iter_collection_videos(collection_id)` | Videos in a collection |
| `user_playlists_typed(sec_uid)` / `iter_user_playlists(sec_uid)` | Playlists as `Playlist` models |
| `user_playlists(sec_uid)` | Raw playlist data |
| `playlist_videos(playlist_id)` / `iter_playlist_videos(playlist_id)` | Videos in a playlist |
| `user_stories(user_id_or_username)` | Raw active stories |
| `user_followers(sec_uid)` / `user_following(sec_uid)` | Returns `(users, min_cursor, max_cursor, has_more)` |
| `iter_user_followers(sec_uid)` / `iter_user_following(sec_uid)` | The same accounts, one at a time |

</details>

<details>
<summary><b>Analytics</b> (<i>login</i>)</summary>

| Method | Description |
|---|---|
| `account_analytics(days=7)` | Views, profile views, likes, comments, shares, followers, and audience as `AccountAnalytics` |
| `video_analytics(id_or_url)` | Views, watch time, finish rate, traffic sources, and audience for your own post as `VideoAnalytics` |
| `insights(requests)` | Raw answer for any TikTok Studio figures you name |

</details>

<details>
<summary><b>Videos and feeds</b></summary>

| Method | Description |
|---|---|
| `video_info(id_or_url)` | Full metadata as a `Video` |
| `video_download(id_or_url, folder)` | Save the MP4 and return its path |
| `video_download_by_url(url, folder)` | Alias for `video_download()` |
| `photo_download(id_or_url, folder)` | Save carousel slides and return their paths |
| `video_subtitles(id_or_url)` | `(language, webvtt_text)` |
| `video_transcript(id_or_url)` | Plain-text transcript |
| `resolve_video_id(id_or_url)` | Numeric ID from a URL or short link |
| `fyp()` | For You feed, as a list of videos |
| `following_feed()` | Following feed, as a list of videos (*login*) |
| `related(video_id)` | Related videos, as a list |
| `preload()` | Preloaded feed items, as a list |
| `explore_categories()` | Explore categories as `ExploreCategory` models |
| `explore(category)` | Explore videos by category name or number; returns `(videos, has_more)` |
| `video_reposters(video_id)` / `iter_video_reposters(video_id)` | Accounts that reposted a video |

</details>

<details>
<summary><b>Search, hashtags, and sounds</b></summary>

| Method | Description |
|---|---|
| `search_videos(keyword)` / `iter_search_videos(keyword)` | Video search |
| `search_users_typed(keyword)` / `iter_search_users(keyword)` | User search |
| `search_suggest(keyword)` | Autocomplete suggestions, as a list |
| `search(keyword)` / `search_users(keyword)` | Raw JSON results |
| `hashtag_info(name)` | Hashtag and its totals as a `HashtagDetail` |
| `hashtag_detail(name)` | Raw hashtag data |
| `hashtag_videos(name_or_id)` / `iter_hashtag_videos(name_or_id)` | Videos for a hashtag |
| `effect_info(id_or_link)` | An effect's name, creator, and totals, as an `Effect` |
| `effect_videos(id_or_link)` / `iter_effect_videos(id_or_link)` | Videos that use an effect |
| `music_info(music_id)` | Sound metadata as a `Music` |
| `music_detail(music_id)` | Raw sound data |
| `music_videos(music_id)` / `iter_music_videos(music_id)` | Videos using a sound |
| `music_download(music_id, folder)` | Save the MP3 and return its path |

</details>

<details>
<summary><b>LIVE</b></summary>

| Method | Description |
|---|---|
| `live_user_room(username)` | A user's current or last room as a `LiveRoom` |
| `is_user_live(username)` | Whether a user is LIVE now |
| `live_room_info(room_id)` | Room details, including HLS and FLV stream URLs |
| `live_rooms_info(room_ids)` | The same for several rooms, as a dictionary keyed by room ID |
| `live_check_alive(room_ids)` | Whether each room is LIVE, as a dictionary |
| `live_gift_list(room_id)` | Gifts available in a room |
| `search_live(keyword)` / `iter_search_live(keyword)` | Search active streams (*login*) |
| `live_listener(room_id_or_username)` | Call your functions as events arrive |
| `stream_live_events(room_id_or_username)` | Loop over events as they arrive; reconnects on its own |
| `iter_live_events(room_id)` | The same events by polling; stops after `max_polls` (default 10) |
| `live_poll_messages(room_id)` | A single poll, as a `WebcastFetchResult` |
| `live_send_chat(room_id, text)` | Post in the LIVE chat (*login*) |

</details>

<details>
<summary><b>Interactions and comments</b></summary>

These methods need a login, except for reading comments and replies. The ones that change something accept `check=True`, which raises `ActionBlocked` if TikTok rejects the action.

| Method | Description |
|---|---|
| `like(video_id)` / `unlike(video_id)` | Like or unlike a video |
| `favorite(video_id, sec_uid=...)` / `unfavorite(video_id, sec_uid=...)` | Save or unsave a video |
| `follow(username)` / `unfollow(username)` | Follow or unfollow a user; `user_id` and `sec_user_id` also work. `check=True` confirms it on the profile |
| `repost(video_id)` / `unrepost(video_id)` | Repost a video or remove the repost |
| `comments(video_id)` / `iter_comments(video_id)` | Comments on a video |
| `comment_replies(video_id, comment_id)` / `iter_comment_replies(video_id, comment_id)` | Replies to a comment |
| `comment(video_id, text)` | Post a comment |
| `comment_reply(video_id, comment_id, text)` | Reply to a comment |
| `comment_delete(cid=..., aweme_id=...)` | Delete a comment |
| `comment_like(cid=..., aweme_id=...)` / `comment_unlike(cid=..., aweme_id=...)` | Like or unlike a comment |

`aweme_id` is TikTok's internal name for a video ID.

</details>

<details>
<summary><b>Uploads and direct messages</b></summary>

| Method | Description |
|---|---|
| `upload(video_path, caption)` | Upload and publish a video |
| `photo_upload(images, caption="", title=..., cover=0, music=...)` | Publish 1 to 35 photos as one post |
| `visibility(video_id, visibility=...)` | Change who can see a video |
| `delete_video(video_id)` | Delete one of your videos |
| `direct_inbox()` | Decoded inbox |
| `direct_conversations()` | List of conversations |
| `direct_conversation_info(conversation_id, conversation_short_id=...)` | Details of a conversation |
| `direct_create_conversation(user_ids)` | Open or create a conversation |
| `direct_messages(conversation_id, conversation_short_id=...)` | Messages in a conversation |
| `direct_listener()` | Call your functions as messages arrive |
| `stream_direct_events()` | Loop over messages, reactions, unsends, and typing as they happen; reconnects on its own |
| `direct_send(conversation_id, text, conversation_short_id=...)` | Send a text message |
| `direct_share(conversation_id, post, conversation_short_id=...)` | Send a TikTok post (a link, an ID, or a `Video`) |
| `direct_send_photo(conversation_id, photo, conversation_short_id=...)` | Send a picture (PNG, JPEG, or WebP), stored encrypted |
| `direct_react(conversation_id, conversation_short_id=..., server_message_id=..., key=...)` | Add an emoji reaction; `remove=True` takes it off |
| `direct_recall_message(conversation_id, conversation_short_id=..., server_message_id=...)` | Unsend a message for everyone |
| `direct_delete_message(conversation_id, conversation_short_id=..., message_id=...)` | Delete a message for yourself |
| `direct_delete_conversation(conversation_id, conversation_short_id=...)` | Delete a conversation for yourself |
| `direct_mark_read(conversation_id, conversation_short_id=...)` | Mark a conversation as read |
| `direct_typing(conversation_id, conversation_short_id=...)` | Show or clear the typing indicator |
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
| `LoginRequired` | TikTok only answers this to a logged-in user. It depends on the country: from the US, for example, video search needs a login. Also an `AuthError` |
| `RateLimited` | TikTok returned HTTP 429 and any retries ran out |
| `NetworkError` | The connection or proxy failed, or TikTok returned a server error, and any retries ran out |
| `LiveDisconnected` | The connection to a LIVE was lost and could not be restored (a kind of `NetworkError`) |
| `MessagesDisconnected` | The connection for direct messages was lost and could not be restored (a kind of `NetworkError`) |
| `NotLive` | The user or room is not LIVE (a kind of `NotFound`) |
| `ActionBlocked` | TikTok rejected or dropped an action called with `check=True`, or did not deliver a message |
| `ActionPaused` | The library held an action back because of the [action limits](#action-limits); nothing was sent |
| `PrivateAccount` | The account or video is private |
| `SignatureError` | The response was still empty after a token refresh and retry |
| `NotFound` | The user, video, sound, or hashtag does not exist, or a video has no subtitles |
| `InvalidResponse` | The response was malformed or missing expected data |
| `CaptchaRequired` | TikTok asked for a CAPTCHA, during login or on a request |
| `LoginError` | Login failed; see the subclasses `WrongCredentials`, `LoginRateLimited`, `AccountLocked`, and `OTPError` |
| `UploadError` | An upload step failed or an option was invalid |
| `SignerError` | Request signing failed (closed signer, remote `HttpSigner` error, or optional `NodeSigner` failure) |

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

### Browser identity

The client presents itself as one ordinary browser, and every request says the same thing about it:

* **Browser:** the newest Chrome that `curl_cffi` can imitate. The user agent, the client hints, the query, and the TLS connection all name the same version and system. Pass `ua=` to use your own browser's user agent, and the rest follows it.
* **Device ID and region:** the ones TikTok gives the client when it loads its first page. A login keeps its device ID in `settings.json`.
* **Time zone:** your computer's. Behind a proxy it is not sent, and New York is used instead. The same goes for Windows, where it can't be read.

If you use a proxy, call `set_locale()` with the region and time zone of the proxy, so that they agree. For a login, use the same proxy every time.

This keeps the client from contradicting itself. It does not make scripted likes or follows count, and it does not get around limits or CAPTCHAs.

Reading has no delay by default. Set `delay_range` for anything beyond a few requests.

### Action limits

Anything that changes something on TikTok (likes, follows, favorites, comments, reposts, posts, and messages) is slowed down by default:

| Rule | Default |
|---|---|
| Pause between two actions | 30 to 90 seconds, picked at random |
| Actions an hour | 15 |
| Actions in 24 hours | 60 |
| Break after a warning from TikTok | 24 hours |

An action called too early waits for its turn. One that is over a limit, or falls in a break, raises `ActionPaused` and is not sent. A break starts when TikTok drops or refuses an action, asks for a CAPTCHA, answers that there were too many requests, or ends the login soon after other actions. A post that doesn't exist, or a person who doesn't accept your messages, does not start one.

```python
from tiktokrapi import ActionLimits, Client
from tiktokrapi.exceptions import ActionPaused

cl = Client.from_settings(
    "settings.json",
    action_limits=ActionLimits(gap=(60, 180), per_hour=10, per_day=30),   # None turns them off
)
try:
    cl.like(video_id)
except ActionPaused as e:
    print(e, e.until, e.reason)

cl.actions.paused_until   # a datetime, or None
cl.actions.resume()       # end a break early
```

* **Saved with the login:** the history is kept in `settings.json`, so it also holds across scripts, commands, and new logins to the same account. A client that doesn't save its settings only remembers its own actions.
* **Taking something back always works:** deleting, unsending, making something private, and blocking keep their distance from other actions, but no limit or break stops them.
* **Not counted:** marking messages as read, the typing indicator, and opening a conversation.
* **From the command line:** `tiktokrapi limits` shows what is left, and `tiktokrapi limits --resume` ends a break.

TikTok does not publish its limits, so these numbers are careful guesses and no guarantee.

### Retries and proxy pools

```python
from tiktokrapi import Client, ProxyPool

cl = Client(
    proxy_pool=ProxyPool(["http://proxy1:8080", "http://proxy2:8080"]),
    max_retries=3,       # retries after HTTP 429, HTTP 5xx, or a failed connection; default 0
    backoff_base=1.0,    # waits 1s, 2s, 4s
)
```

By default the pool moves to the next proxy whenever a request is retried, or when TikTok rejects a token. With `max_retries=0`, a dead proxy raises `NetworkError` and stays selected. Use `strategy="round_robin"` to switch on every request. A logged-in client still stays on one proxy until it fails, unless you pass `sticky_when_authenticated=False`.

Actions such as commenting, liking, messaging, and publishing a video are retried only when TikTok cannot have carried them out: after HTTP 429, or when no connection was made. If the connection drops later than that, the action raises `NetworkError` instead of risking a duplicate, so check whether it went through before you try again.

To decide for yourself what to do about an error, pass `handle_exception`. Return `True` to try the request again, at most twice. This also repeats actions, so check `ctx.method` if you return `True` for a `NetworkError`:

```python
import time

from tiktokrapi import Client
from tiktokrapi.exceptions import RateLimited


def recover(ctx, exc):
    if isinstance(exc, RateLimited):
        time.sleep(60)
        return True
    return False


cl = Client(handle_exception=recover)
```

### Session stores

A store loads the session at startup and saves it when tokens change. `FileSessionStore` and `MemorySessionStore` are built in:

```python
from tiktokrapi import Client, FileSessionStore

cl = Client(store=FileSessionStore("settings.json"))
```

To use Redis, a database, or anything else, pass an object with `load()`, which returns `ClientSettings` or `None`, and `save(settings)`.

### Remote signer

`HttpSigner` gets signatures from your own HTTP service instead of the built-in pure-Python signer:

```python
from tiktokrapi import Client, DeviceProfile, HttpSigner

device = DeviceProfile.desktop_mac()
cl = Client(device=device, signer=HttpSigner("https://signer.example.com/sign", ua=device.ua))
```

The service receives a JSON `POST` with `url`, `ua`, `body`, `counters`, and `ubcode`, and must answer with `{"signedUrl": "..."}`. It sees the full request, including your `msToken`, so only use one you trust.

## Async Client

`AsyncClient` runs natively on `curl_cffi.requests.AsyncSession` using the same Sans-I/O `endpoints/` specs and `AsyncServiceRegistry` (`cl.services`) as `Client`. Prefer `await AsyncClient.create(...)` or `await AsyncClient.from_settings_async(...)` so session warmup does not block the event loop:

```python
import asyncio

from tiktokrapi import AsyncClient


async def main():
    async with await AsyncClient.from_settings_async("settings.json", delay_range=(1.0, 2.0)) as cl:
        user = await cl.user_detail(unique_id="khaby.lame")
        async for video in cl.iter_user_posts(user.sec_uid, amount=10):
            print(video.url)


asyncio.run(main())
```

It has the same methods as `Client`, except for `start_qr_login`, `dump_session`, and `load_session`. Await normal methods and use `async for` with `iter_*`, `stream_live_events()`, and `stream_direct_events()`. With `live_listener()` and `direct_listener()`, use `await listener.run()`; the functions you register can be `async`.

## Plugins

A plugin can inspect or change requests. Override only the hooks you need:

```python
import time

from tiktokrapi import Client, Plugin


class Timing(Plugin):
    def before_request(self, ctx):
        ctx.extra["start"] = time.monotonic()

    def after_response(self, ctx, response):
        elapsed = time.monotonic() - ctx.extra["start"]
        print(ctx.method, ctx.path, response.status_code, f"{elapsed:.2f}s")


cl = Client(plugins=[Timing()])
```

The available hooks are `on_attach`, `on_detach`, `before_request`, `after_response`, `on_error`, and `handle_exception`. Request hooks run once per attempt, so a retried call triggers them again. Use `cl.use(plugin)` and `cl.detach(plugin)` to add or remove plugins later. Hooks cover signed API calls, not file downloads, direct messages, or LIVE rooms and events.

Two plugins are built in:

```python
from tiktokrapi import Client, DebugRecorderPlugin, RateLimiterPlugin

recorder = DebugRecorderPlugin(max_entries=50)
cl = Client(plugins=[RateLimiterPlugin(30, burst=5), recorder])   # at most 30 requests a minute

cl.user_detail(unique_id="khaby.lame")
print(recorder.last.path, recorder.last.status_code, recorder.last.elapsed_ms)
```

## How It Works

```
tiktokrapi/
├── __init__.py      Client facade (flat instagrapi-style methods + client.services)
├── async_client.py  Native AsyncClient backed by AsyncHttpClient + AsyncServiceRegistry
├── http.py          Sync curl_cffi transport, retries, streaming downloads, plugin hooks
├── async_http.py    Native async curl_cffi.AsyncSession transport
├── endpoints/       Pure Sans-I/O request builders and response parsers (no I/O)
├── services/        Composable dependency-injected sync & async domain services
├── pagination.py    Shared sync & async paginators with stuck-cursor and dedupe guards
├── cache.py         Bounded thread-safe LRU+TTL cache
├── _browser.py      One consistent browser: headers, TLS version, region, and time zone
├── pacing.py        ActionLimits and ActionPacer: pauses, limits, and breaks for actions
├── plugins.py       Plugin, RateLimiterPlugin, DebugRecorderPlugin, ProxyPool, SessionStore
├── settings.py      DeviceProfile presets (Mac/Win/Linux/Android/iOS) and ClientSettings
├── types.py         Defensive Pydantic v2 models
├── extractors.py    Raw JSON & HTML hydration adapters
├── im_proto.py      Zero-dependency ByteDance IM protobuf codec (all tags verified from APK)
├── webcast_proto.py Zero-dependency TikTok LIVE Webcast protobuf decoder (verified from APK)
├── live.py          Event handlers for LIVE streams (`live_listener`)
├── _live_engine.py  LIVE reconnect, resume, and end-of-stream rules shared by both clients
├── exceptions.py    Error hierarchy (AuthError, ActionBlocked, PrivateAccount, ...)
├── cli.py / _ui.py  Command-line tool and terminal UI
├── auth/            QR, password, email-code, TOTP/email 2FA, and browser/CDP login
├── signer/          Built-in pure-Python signer (X-Bogus + X-Gnarly), optional NodeSigner, HttpSigner
└── mixins/          Backward-compatible flat-method mixins delegating to services/
```

Each API call is built from the device profile, signed with `X-Bogus` and `X-Gnarly` in pure Python (or via a pluggable `HttpSigner` / `NodeSigner`), and sent with a Chrome TLS fingerprint. If TikTok answers with an empty body, the client refreshes its `msToken` and retries once; `user_detail()` and `video_info()` automatically fall back to HTML hydration if TikTok soft-rejects the JSON endpoint.

## Live Verification Status

Last checked against TikTok on **2026-12-30**.

| Area | Verified live |
|---|---|
| Session | `login_qr`, `is_session_valid`, settings save and load, `account_info`, `account_settings`, `notifications`, `notification_counts` |
| Users & Playlists | `user_detail` (including HTML hydration fallback), `me`, `user_posts` (including `/api/creator/item_list/` fallback), `user_reposts` (including `/tiktok/v1/upvote/item/list` fallback), `user_upvotes`, `video_reposters`, `user_liked`, `user_saved`, `user_playlists`, `user_playlists_typed`, `playlist_videos`, `user_collections`, `collection_videos`, `blocked_users`, `follow_requests`, `user_followers`, `user_following`, `user_stories` |
| Videos & Feeds | `fyp`, `preload`, `following_feed`, `related`, `explore_categories`, `explore`, `video_info` (including HTML hydration fallback), `video_download` (sync & async streaming), `photo_download`, `video_subtitles`, `video_transcript` |
| Discovery & LIVE | `search`, `search_videos`, `search_users`, `search_users_typed`, `search_suggest`, `search_live`, `live_user_room`, `is_user_live`, `live_room_info`, `live_rooms_info`, `live_check_alive`, `live_gift_list`, `live_poll_messages`, `iter_live_events`, `stream_live_events` (including recovery from dropped connections and the end of a LIVE), `live_listener`, `hashtag_detail`, `hashtag_info`, `hashtag_videos`, `effect_info`, `effect_videos`, `music_detail`, `music_videos`, `music_download` |
| Analytics | `account_analytics`, `video_analytics` (on a photo post), `insights` |
| Comments | `comments`, `comment_replies`; `comment_like`, `comment_unlike`, `comment_delete` (before the Python signer) |
| Actions | `block`, `unblock`, `accept_follow_request`, `decline_follow_request`, `favorite`, `unfavorite` (before the Python signer), `upload`, `photo_upload` (without a sound), `delete_video`, `set_private` |
| Messages | `direct_inbox`, `direct_conversations`, `direct_create_conversation`, `direct_messages`, `direct_send`, `direct_react`, `direct_recall_message`, `direct_delete_message`, `direct_mark_read`, `direct_typing`, `stream_direct_events` |
| Client | Native `AsyncClient` (`curl_cffi.AsyncSession`) reads, iterators, and streaming download; `ServiceRegistry`/`AsyncServiceRegistry`; plugins; `FileSessionStore` |

**Verified against `tiktok-48-4-2.apk` & unit-tested (not yet mutated or confirmed live on web):** `direct_conversation_info` (`cmd=608`), `direct_delete_conversation` (`cmd=603`), `repost`/`unrepost`, `live_send_chat`, password login, `login_email_code`, `login_by_sessionid`, `comment_reply`, `direct_relations` (returned `status_code=4`), `visibility`, and `ProxyPool`.

**Not working or not delivered in tests:**

- `like` and `comment`: both worked before the Python signer. On 30 December 2026, TikTok answered "OK" to one of each, but the like was never counted and nobody could see the comment. `check=True` reports both. That was one try from a small spare account whose messages TikTok already refused, so yours may be treated differently.
- `follow`: TikTok answered "OK" but ignored every follow sent through the library. `check=True` reports this. `unfollow` has not been rechecked.
- `direct_share` and `direct_send_photo`: the picture was stored, but TikTok refused both messages. The test account was refused plain text soon afterwards, so the cause may be a limit on that account.

## Development

```bash
git clone https://github.com/Oyetomi/tiktok-web-api.git
cd tiktok-web-api
pip install -e ".[dev]"
pytest tests/
ruff check tiktokrapi/ tests/
```

The web app is a Next.js project in `web/`. Building it needs Node.js 20.9 or newer, and puts the result in `tiktokrapi/app/static/`, which is committed so that users don't need Node.js:

```bash
cd web
npm install
npm run build
```

`npm run build:demo` builds [the demo](https://oyetomi.github.io/tiktok-web-api/) into `web/out-demo/`. It uses the saved examples in `web/demo/` and never contacts TikTok. Every push to `main` that changes `web/` publishes it.

Every release is described in the [changelog](https://github.com/Oyetomi/tiktok-web-api/blob/main/CHANGELOG.md). Issues and pull requests are welcome. When reporting a bug, include the method you called and the full exception, and remove any cookies, tokens, or account details first.

## Disclaimer

This project is not affiliated with, endorsed by, or sponsored by TikTok or ByteDance. Automated access may breach TikTok's Terms of Service and can lead to rate limits or account suspension. You are responsible for how you use it, including respecting privacy, copyright, and local law.

## License

Distributed under the [MIT License](https://github.com/Oyetomi/tiktok-web-api/blob/main/LICENSE). The pure-Python `X-Gnarly` implementation in [`tiktokrapi/signer/xgnarly.py`](tiktokrapi/signer/xgnarly.py) is ported from JavaScript code based on [carcabot/tiktok-xgnarly-decoded](https://github.com/carcabot/tiktok-xgnarly-decoded) (MIT License; see [THIRD_PARTY_NOTICES.md](https://github.com/Oyetomi/tiktok-web-api/blob/main/THIRD_PARTY_NOTICES.md)).
