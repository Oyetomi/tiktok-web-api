# Changelog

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
