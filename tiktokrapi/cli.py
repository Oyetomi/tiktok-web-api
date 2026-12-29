"""Built-in command-line interface for tiktokrapi (stdlib argparse only)."""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path

from . import Client
from .types import Video


def _open_client(settings: str | None, proxy: str | None) -> Client:
    if settings and Path(settings).exists():
        return Client.from_settings(settings, proxy=proxy, delay_range=(0.4, 0.9))
    return Client(proxy=proxy, delay_range=(0.4, 0.9))


def _fmt_count(n: int | None) -> str:
    if n is None:
        return "?"
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.1f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def _format_video_lines(v: Video, idx: int) -> str:
    dt = v.created_at.strftime("%Y-%m-%d") if v.created_at else "unknown   "
    views = _fmt_count(v.stats.play_count if v.stats else None)
    likes = _fmt_count(v.stats.digg_count if v.stats else None)
    cmts = _fmt_count(v.stats.comment_count if v.stats else None)
    dur = f"{v.video.duration}s" if (v.video and v.video.duration) else "?"
    desc = " ".join((v.desc or "").split())[:72]
    return (
        f"  {idx}. [{dt}]  views={views:<6} likes={likes:<6} cmts={cmts:<5} dur={dur:<4}  {desc}\n"
        f"     {v.url}"
    )


def _video_to_json_dict(v: Video) -> dict:
    d = v.model_dump(mode="json")
    d["url"] = v.url
    d["created_at"] = v.created_at.isoformat() if v.created_at else None
    return d


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tiktokrapi",
        description="Modern instagrapi-style TikTok web API CLI.",
    )
    parser.add_argument("--settings", default="settings.json", help="Path to settings.json (default: settings.json)")
    parser.add_argument("--proxy", default=None, help="Optional HTTP(S) proxy URL")

    sub = parser.add_subparsers(dest="command", required=True)

    p_qr = sub.add_parser("login-qr", help="Pure-HTTP QR-code login (saves settings.json)")
    p_qr.add_argument("--qr-out", default="tiktok_login_qr.png", help="Where to save QR PNG")
    p_qr.add_argument("--no-open", action="store_true", help="Do not auto-open the QR PNG")
    p_qr.add_argument("--timeout", type=float, default=120.0, help="Poll timeout in seconds")

    sub.add_parser("me", help="Show logged-in account profile")

    p_user = sub.add_parser("user", help="Fetch user profile by @username")
    p_user.add_argument("username", help="TikTok handle (with or without @)")
    p_user.add_argument("--posts", type=int, default=0, help="Also list N latest videos (newest first)")
    p_user.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON")

    p_dl = sub.add_parser("download", help="Download a TikTok video MP4 by ID or URL")
    p_dl.add_argument("target", help="Video ID, full URL, or vm.tiktok.com short link")
    p_dl.add_argument("--out", default=".", help="Output directory")

    p_photo = sub.add_parser("photo", help="Download all slides of a TikTok photo-carousel post")
    p_photo.add_argument("target", help="Post ID or URL")
    p_photo.add_argument("--out", default=".", help="Output directory")
    p_photo.add_argument("--audio", action="store_true", help="Also download the post sound MP3")

    p_sub = sub.add_parser("transcript", help="Print spoken transcript (WebVTT stripped) for a video")
    p_sub.add_argument("target", help="Video ID or URL")
    p_sub.add_argument("--lang", default=None, help="Preferred language prefix (e.g. eng)")
    p_sub.add_argument("--vtt", action="store_true", help="Print raw WebVTT instead of plain text")

    p_mus = sub.add_parser("music", help="Download a TikTok sound MP3 by music ID")
    p_mus.add_argument("music_id", help="Numeric TikTok music ID")
    p_mus.add_argument("--out", default=".", help="Output directory")

    p_search = sub.add_parser("search", help="Search TikTok videos or users")
    p_search.add_argument("keyword", help="Search query")
    p_search.add_argument("--users", action="store_true", help="Search users instead of videos")
    p_search.add_argument("--count", type=int, default=10, help="Number of results")
    p_search.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON")

    args = parser.parse_args(argv)

    if args.command == "login-qr":
        with Client(proxy=args.proxy) as cl:
            def _on_qr(qr) -> None:
                p = qr.save_png(args.qr_out)
                print(f"QR saved to {p} — scan with the TikTok mobile app", flush=True)
                if not args.no_open and platform.system() == "Darwin":
                    subprocess.run(["open", str(p)], check=False)

            cl.login_qr(
                on_qr=_on_qr,
                on_status=lambda s: print(f"status: {s}", flush=True),
                timeout=args.timeout,
            )
            cl.dump_settings(args.settings)
            info = (cl.account_info().get("data") or {})
            print(f"Logged in as @{info.get('username') or '?'} -> saved {args.settings}")
        return 0

    with _open_client(args.settings, args.proxy) as cl:
        if args.command == "me":
            me = cl.me()
            out = me.model_dump(mode="json")
            out["url"] = me.url
            print(json.dumps(out, indent=2))
        elif args.command == "user":
            u = cl.user_detail(unique_id=args.username)
            posts: list[Video] = []
            if args.posts > 0:
                posts = list(
                    cl.iter_user_posts(u.sec_uid, amount=args.posts, page_size=min(30, args.posts))
                )
            if args.as_json:
                user_dict = u.model_dump(mode="json")
                user_dict["url"] = u.url
                payload = {"user": user_dict, "posts": [_video_to_json_dict(v) for v in posts]}
                print(json.dumps(payload, indent=2))
            else:
                st = u.stats
                print(
                    f"@{u.unique_id} ({u.nickname}) | "
                    f"followers={_fmt_count(st.follower_count if st else None)} | "
                    f"following={_fmt_count(st.following_count if st else None)} | "
                    f"videos={_fmt_count(st.video_count if st else None)} | "
                    f"{u.url}"
                )
                if posts:
                    print(f"Latest {len(posts)} posts (newest first):")
                    for i, v in enumerate(posts, 1):
                        print(_format_video_lines(v, i))
        elif args.command == "download":
            out = cl.video_download(args.target, folder=args.out)
            print(f"Downloaded -> {out} ({out.stat().st_size} bytes)")
        elif args.command == "photo":
            paths = cl.photo_download(args.target, folder=args.out, include_audio=args.audio)
            print(f"Downloaded {len(paths)} files -> {paths[0].parent}")
        elif args.command == "transcript":
            if args.vtt:
                lang, vtt = cl.video_subtitles(args.target, language=args.lang)
                print(f"# language: {lang}\n{vtt}")
            else:
                print(cl.video_transcript(args.target, language=args.lang))
        elif args.command == "music":
            out = cl.music_download(args.music_id, folder=args.out)
            print(f"Downloaded -> {out} ({out.stat().st_size} bytes)")
        elif args.command == "search":
            if args.users:
                users, _, _ = cl.search_users_typed(args.keyword, count=args.count)
                if args.as_json:
                    print(json.dumps([{**u.model_dump(mode="json"), "url": u.url} for u in users], indent=2))
                else:
                    for i, u in enumerate(users, 1):
                        fc = _fmt_count(u.stats.follower_count if u.stats else None)
                        print(f"  {i}. @{u.unique_id:<22} followers={fc:<6} {u.nickname}  {u.url}")
            else:
                vids = list(cl.iter_search_videos(args.keyword, amount=args.count))
                if args.as_json:
                    print(json.dumps([_video_to_json_dict(v) for v in vids], indent=2))
                else:
                    for i, v in enumerate(vids, 1):
                        print(_format_video_lines(v, i))
    return 0


if __name__ == "__main__":
    sys.exit(main())
