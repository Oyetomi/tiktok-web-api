# Changelog

## 0.1.2

**The client no longer contradicts itself.** Each request named two versions of Chrome, looked like a page load, and always claimed to come from New York.

- The user agent, client hints, query, and TLS connection now name the same browser version and system, in every device profile
- API requests are sent as a script on the page sends them, not as a page load
- The device ID and region are the ones TikTok gives the client, instead of a random ID and always the US
- The time zone is your computer's, except behind a proxy or on Windows
- Settings files from older versions are updated when they are loaded; anything you set yourself is kept

**Changed**

- `ProxyPool(strategy="round_robin")` keeps a logged-in client on one proxy until it fails. Pass `sticky_when_authenticated=False` for the old behavior
- `DeviceProfile` fields such as `region` and `tz_name` are empty until you set them

**Fixed**

- `set_locale()` had no effect on requests
- Logging in through your own browser on Windows or Linux saved it as a Mac
- `set_device()` kept the TLS connection of the previous device
- When TikTok wanted a login first, reads such as video search came back empty. They now raise the new `LoginRequired`

## 0.1.1

**Actions now slow down by themselves.** TikTok flagged a test account after a few quick actions, so likes, follows, comments, posts, and messages are now spaced out and limited.

- Actions wait 30 to 90 seconds for each other, with at most 15 an hour and 60 a day
- After TikTok drops or refuses an action, further actions stop for 24 hours with the new `ActionPaused` error
- The history is saved in `settings.json`, so it holds across scripts, commands, and new logins
- Deleting, unsending, hiding, and blocking are spaced out too, but never stopped
- `tiktokrapi limits` shows how many actions are left, and `--resume` ends a pause
- To change the limits or turn them off, pass `action_limits` to `Client`

**If your code sends actions in a row,** each call can now take over a minute or raise `ActionPaused`. Reading TikTok is as fast as before.

**Fixed**

- In the async client, requests started together ignored `delay_range` and all went out at once
- `RateLimiterPlugin` held up the whole program while it waited in the async client

## 0.1.0

The first release.

**Reading TikTok, with no login**

- Profiles, posts, comments, playlists, search, hashtags, sounds, effects, and Explore, as typed models
- Video, photo, and sound downloads, subtitles, and transcripts
- LIVE chat, gifts, and viewer numbers as they happen, with automatic reconnects
- `tiktokrapi app`: creator reports and a LIVE view in your browser ([demo](https://oyetomi.github.io/tiktok-web-api/))
- A command-line tool, and sync and async Python clients
- Request signing in pure Python, so Node.js and a browser aren't needed

**Your own account, after logging in**

- TikTok Studio analytics, notifications, saved posts, collections, follow requests, and blocked accounts
- Direct messages as they arrive

**Experimental**

- Uploading, liking, following, commenting, blocking, and sending messages. TikTok limits automated accounts: in our tests it ignored follows, a like, and a comment, and after three actions it ended the login and warned that the account may be at risk. Use a spare account. The [status section](https://github.com/Oyetomi/tiktok-web-api#live-verification-status) lists what has been confirmed.
