"""Built-in command-line interface for tiktokrapi (stdlib argparse only)."""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path

from . import Client


def _open_client(settings: str | None, proxy: str | None) -> Client:
    if settings and Path(settings).exists():
        return Client.from_settings(settings, proxy=proxy, delay_range=(0.4, 0.9))
    return Client(proxy=proxy, delay_range=(0.4, 0.9))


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
    p_user.add_argument("--posts", type=int, default=0, help="Also list N latest videos")

    p_dl = sub.add_parser("download", help="Download a TikTok video MP4 by ID or URL")
    p_dl.add_argument("target", help="Video ID, full URL, or vm.tiktok.com short link")
    p_dl.add_argument("--out", default=".", help="Output directory")

    p_mus = sub.add_parser("music", help="Download a TikTok sound MP3 by music ID")
    p_mus.add_argument("music_id", help="Numeric TikTok music ID")
    p_mus.add_argument("--out", default=".", help="Output directory")

    p_search = sub.add_parser("search", help="Search TikTok videos or users")
    p_search.add_argument("keyword", help="Search query")
    p_search.add_argument("--users", action="store_true", help="Search users instead of videos")
    p_search.add_argument("--count", type=int, default=10, help="Number of results")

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
            print(json.dumps(me.model_dump(mode="json"), indent=2))
        elif args.command == "user":
            u = cl.user_detail(unique_id=args.username)
            print(f"@{u.unique_id} ({u.nickname}) | followers={u.stats.follower_count if u.stats else '?'}")
            if args.posts > 0:
                for v in cl.iter_user_posts(
                    u.sec_uid, amount=args.posts, page_size=min(30, args.posts)
                ):
                    print(f"  {v.id}  likes={v.stats.digg_count if v.stats else '?'}  {v.desc[:60]}")
        elif args.command == "download":
            out = cl.video_download(args.target, folder=args.out)
            print(f"Downloaded -> {out} ({out.stat().st_size} bytes)")
        elif args.command == "music":
            out = cl.music_download(args.music_id, folder=args.out)
            print(f"Downloaded -> {out} ({out.stat().st_size} bytes)")
        elif args.command == "search":
            if args.users:
                users, _, _ = cl.search_users_typed(args.keyword, count=args.count)
                for u in users:
                    print(f"@{u.unique_id:<22} followers={u.stats.follower_count if u.stats else '?'}  {u.nickname}")
            else:
                for v in cl.iter_search_videos(args.keyword, amount=args.count):
                    print(f"{v.id}  @{v.author.unique_id:<18}  {v.desc[:60]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
