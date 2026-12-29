"""Built-in command-line interface for tiktokrapi (stdlib only)."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import platform
import shutil
import subprocess
import sys
import textwrap
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from . import Client, exceptions
from .im_proto import DirectMessage
from .mixins.feed import parse_webvtt_transcript
from .types import Comment, Music, User, Video

_SEP = "  ·  "

_LOGIN_MENU: tuple[tuple[str, str, str, str], ...] = (
    ("1", "qr", "Scan a QR code with the TikTok mobile app", "recommended"),
    ("2", "password", "Email or username + password (HTTP with browser fallback)", ""),
    ("3", "email", "Passwordless 6-digit email verification code", ""),
    ("4", "session", "Paste an existing sessionid cookie", ""),
    ("5", "cdp", "Import an already logged-in Chrome/Brave session (CDP)", ""),
)

_LOGIN_CHOICE_MAP: dict[str, str] = {
    "": "qr",
    "1": "qr",
    "qr": "qr",
    "2": "password",
    "password": "password",
    "pass": "password",
    "3": "email",
    "email": "email",
    "code": "email",
    "4": "session",
    "session": "session",
    "sessionid": "session",
    "5": "cdp",
    "cdp": "cdp",
    "browser": "cdp",
    "chrome": "cdp",
}

_QR_STATUS_LABELS: dict[str, tuple[str, str]] = {
    "new": ("waiting", "Waiting for QR scan in the TikTok mobile app…"),
    "scanned": ("scanned", "QR scanned — tap Confirm in the TikTok app"),
    "confirmed": ("confirmed", "Confirmed! Finalizing session…"),
    "expired": ("expired", "QR code expired"),
    "refused": ("refused", "Login refused in app"),
}


class _Style:
    """Minimal ANSI styler that disables itself on non-TTY or NO_COLOR."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        if not self.enabled or not text:
            return text
        return f"\033[{code}m{text}\033[0m"

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def cyan(self, text: str) -> str:
        return self._wrap("36", text)

    def bold_cyan(self, text: str) -> str:
        return self._wrap("1;36", text)

    def dim_cyan(self, text: str) -> str:
        return self._wrap("2;36", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def bold_green(self, text: str) -> str:
        return self._wrap("1;32", text)

    def magenta(self, text: str) -> str:
        return self._wrap("35", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def red(self, text: str) -> str:
        return self._wrap("1;31", text)


def _is_tty() -> bool:
    return bool(getattr(sys.stdout, "isatty", lambda: False)())


def _use_color(no_color: bool = False) -> bool:
    if no_color or os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    return _is_tty()


def _term_width() -> int:
    cols = shutil.get_terminal_size(fallback=(100, 24)).columns
    return max(60, min(cols, 100))


def _open_client(settings: str | None, proxy: str | None) -> Client:
    if settings and Path(settings).exists():
        return Client.from_settings(settings, proxy=proxy, delay_range=(0.4, 0.9))
    return Client(proxy=proxy, delay_range=(0.4, 0.9))


def _fmt_num(val: float, suffix: str) -> str:
    s = f"{val:.1f}".rstrip("0").rstrip(".")
    return f"{s}{suffix}"


def _fmt_count(n: int | None) -> str:
    if n is None:
        return "?"
    if n >= 1_000_000_000_000:
        return _fmt_num(n / 1_000_000_000_000, "T")
    if n >= 1_000_000_000:
        return _fmt_num(n / 1_000_000_000, "B")
    if n >= 1_000_000:
        return _fmt_num(n / 1_000_000, "M")
    if n >= 1_000:
        return _fmt_num(n / 1_000, "K")
    return str(n)


def _plural(n: int | None, singular: str, plural: str | None = None) -> str:
    return singular if n == 1 else (plural or f"{singular}s")


def _fmt_duration(seconds: int | None) -> str | None:
    if not seconds or seconds <= 0:
        return None
    if seconds < 60:
        return f"{seconds}s"
    mins, secs = divmod(seconds, 60)
    return f"{mins}m {secs:02d}s"


def _fmt_media_tag(v: Video) -> str | None:
    if v.is_photo:
        n = len(v.images)
        return f"photo ({n} {'slide' if n == 1 else 'slides'})"
    return _fmt_duration(v.video.duration if v.video else None)


def _fmt_size(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes} B"


def _fmt_ts(ts: int | None, *, with_time: bool = False) -> str:
    if not ts:
        return "unknown date"
    # ByteDance IM create_time is sometimes in milliseconds
    sec = ts / 1000.0 if ts > 10_000_000_000 else float(ts)
    dt = datetime.fromtimestamp(sec, tz=timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M") if with_time else dt.strftime("%Y-%m-%d")


def _truncate(text: str, max_len: int) -> str:
    clean = " ".join(text.split())
    if len(clean) <= max_len:
        return clean
    if max_len <= 1:
        return "…"
    cut = clean[: max_len - 1]
    last_space = cut.rfind(" ")
    if last_space >= int(max_len * 0.55):
        cut = cut[:last_space].rstrip(" ,;:-.")
    return f"{cut}…"


def _format_header(title: str, subtitle: str, style: _Style, width: int) -> str:
    rule = style.dim("─" * min(width, 84))
    if subtitle:
        sep = style.dim(_SEP)
        return f"{style.bold(title)}{sep}{style.dim(subtitle)}\n{rule}"
    return f"{style.bold(title)}\n{rule}"


def _format_video_card(
    v: Video,
    idx: int,
    *,
    index_width: int,
    show_author: bool,
    style: _Style,
    max_width: int,
) -> str:
    num = style.dim(f"{idx:>{index_width}}.")
    pad = " " * (index_width + 2)
    sep = style.dim(_SEP)

    header_parts: list[str] = []
    if show_author:
        handle = f"@{v.author.unique_id}"
        if v.author.verified:
            handle = f"{handle} ✓"
        header_parts.append(style.bold_cyan(handle))

    if v.created_at:
        dt = v.created_at.strftime("%Y-%m-%d")
        header_parts.append(style.bold(dt) if not show_author else style.dim(dt))
    elif not show_author:
        header_parts.append(style.dim("unknown date"))

    tag = _fmt_media_tag(v)
    if tag:
        header_parts.append(style.magenta(tag) if v.is_photo else style.dim(tag))

    line1 = f"{num} {sep.join(header_parts)}"

    raw_caption = (v.desc or "").strip() or (v.image_title or "").strip()
    caption_limit = max(36, max_width - len(pad))
    if raw_caption:
        line2 = f"{pad}{_truncate(raw_caption, caption_limit)}"
    else:
        line2 = f"{pad}{style.dim('(no caption)')}"

    stat_parts: list[str] = []
    if v.stats:
        stat_parts.append(f"{style.bold(_fmt_count(v.stats.play_count))} {style.dim(_plural(v.stats.play_count, 'view'))}")
        stat_parts.append(f"{style.bold(_fmt_count(v.stats.digg_count))} {style.dim(_plural(v.stats.digg_count, 'like'))}")
        stat_parts.append(f"{style.bold(_fmt_count(v.stats.comment_count))} {style.dim(_plural(v.stats.comment_count, 'comment'))}")
        if v.stats.share_count > 0:
            stat_parts.append(f"{style.bold(_fmt_count(v.stats.share_count))} {style.dim(_plural(v.stats.share_count, 'share'))}")
    else:
        stat_parts.append(style.dim("no stats"))
    line3 = f"{pad}{sep.join(stat_parts)}"

    line4 = f"{pad}{style.dim_cyan(v.url)}"
    return "\n".join((line1, line2, line3, line4))


def _format_video_detail(v: Video, style: _Style, max_width: int) -> str:
    sep = style.dim(_SEP)
    wrap_w = min(max_width, 84)
    handle = f"@{v.author.unique_id}"
    if v.author.verified:
        handle = f"{handle} ✓"

    meta_bits: list[str] = []
    if v.created_at:
        meta_bits.append(v.created_at.strftime("%Y-%m-%d %H:%M UTC"))
    tag = _fmt_media_tag(v)
    if tag:
        meta_bits.append(tag)
    if v.video and v.video.width and v.video.height:
        meta_bits.append(f"{v.video.width}×{v.video.height}")

    title = f"{handle}  ({v.author.nickname})" if v.author.nickname else handle
    lines = [_format_header(title, "  ·  ".join(meta_bits), style, max_width)]

    raw_caption = (v.desc or "").strip() or (v.image_title or "").strip()
    if raw_caption:
        lines.append(textwrap.fill(" ".join(raw_caption.split()), width=wrap_w))
    else:
        lines.append(style.dim("(no caption)"))

    if v.stats:
        stats = [
            f"{style.bold(_fmt_count(v.stats.play_count))} {style.dim('views')}",
            f"{style.bold(_fmt_count(v.stats.digg_count))} {style.dim('likes')}",
            f"{style.bold(_fmt_count(v.stats.comment_count))} {style.dim('comments')}",
            f"{style.bold(_fmt_count(v.stats.share_count))} {style.dim('shares')}",
        ]
        if v.stats.collect_count > 0:
            stats.append(f"{style.bold(_fmt_count(v.stats.collect_count))} {style.dim('saves')}")
        lines.append("")
        lines.append(sep.join(stats))

    details: list[tuple[str, str]] = [("ID", v.id)]
    if v.music and v.music.title:
        m_str = v.music.title
        if v.music.author_name:
            m_str += f" — {v.music.author_name}"
        if v.music.id:
            m_str += f" ({v.music.id})"
        details.append(("Sound", m_str))
    if v.hashtags:
        tags = " ".join(f"#{h.name}" for h in v.hashtags if h.name)
        if tags:
            details.append(("Tags", _truncate(tags, max(36, wrap_w - 12))))
    if v.video and v.video.subtitles:
        langs = sorted({s.language for s in v.video.subtitles if s.language})
        if langs:
            details.append(("Subtitles", ", ".join(langs)))
    details.append(("URL", style.dim_cyan(v.url)))

    lines.append("")
    for k, val in details:
        lines.append(f"{style.dim(f'{k:<10}')} {val}")
    return "\n".join(lines)


def _format_user_header(u: User, style: _Style, max_width: int) -> str:
    sep = style.dim(_SEP)
    handle = f"@{u.unique_id}"
    if u.verified:
        handle = f"{handle} ✓"
    title = style.bold_cyan(handle)
    if u.nickname:
        title += f"  {style.bold(u.nickname)}"
    if u.private_account:
        title += f"  {style.yellow('[private]')}"

    lines = [title]

    if u.stats:
        stats = [
            f"{style.bold(_fmt_count(u.stats.follower_count))} {style.dim(_plural(u.stats.follower_count, 'follower'))}",
            f"{style.bold(_fmt_count(u.stats.following_count))} {style.dim('following')}",
        ]
        if u.stats.heart_count > 0:
            stats.append(f"{style.bold(_fmt_count(u.stats.heart_count))} {style.dim(_plural(u.stats.heart_count, 'like'))}")
        stats.append(f"{style.bold(_fmt_count(u.stats.video_count))} {style.dim(_plural(u.stats.video_count, 'video'))}")
        lines.append(sep.join(stats))

    bio = (u.signature or "").strip()
    if bio:
        lines.append(style.dim(_truncate(bio, max(40, max_width))))

    lines.append(style.dim_cyan(u.url))
    return "\n".join(lines)


def _format_user_card(
    u: User,
    idx: int,
    *,
    index_width: int,
    style: _Style,
    max_width: int,
) -> str:
    num = style.dim(f"{idx:>{index_width}}.")
    pad = " " * (index_width + 2)
    sep = style.dim(_SEP)

    handle = f"@{u.unique_id}"
    if u.verified:
        handle = f"{handle} ✓"
    line1 = f"{num} {style.bold_cyan(handle)}"
    if u.nickname:
        line1 += f"  {style.bold(u.nickname)}"

    meta_parts: list[str] = []
    if u.stats:
        meta_parts.append(f"{style.bold(_fmt_count(u.stats.follower_count))} {style.dim('followers')}")
        if u.stats.video_count > 0:
            meta_parts.append(f"{style.bold(_fmt_count(u.stats.video_count))} {style.dim('videos')}")
    meta_parts.append(style.dim_cyan(u.url))
    lines = [line1, f"{pad}{sep.join(meta_parts)}"]

    bio = (u.signature or "").strip()
    if bio:
        lines.append(f"{pad}{style.dim(_truncate(bio, max(36, max_width - len(pad))))}")

    return "\n".join(lines)


def _format_comment_card(
    c: Comment,
    idx: int,
    *,
    index_width: int,
    replies: list[Comment] | None,
    style: _Style,
    max_width: int,
) -> str:
    num = style.dim(f"{idx:>{index_width}}.")
    pad = " " * (index_width + 2)
    sep = style.dim(_SEP)

    author = f"@{c.user.unique_id}" if (c.user and c.user.unique_id) else "(unknown)"
    if c.user and c.user.verified:
        author = f"{author} ✓"
    dt = _fmt_ts(c.create_time)
    line1 = f"{num} {style.bold_cyan(author)}{sep}{style.dim(dt)}"

    text_w = max(36, min(max_width, 88) - len(pad))
    body = textwrap.fill(" ".join((c.text or "").split()), width=text_w) or style.dim("(empty)")
    body_lines = [f"{pad}{ln}" for ln in body.splitlines()]

    meta = [f"{style.bold(_fmt_count(c.digg_count))} {style.dim(_plural(c.digg_count, 'like'))}"]
    if c.reply_comment_total > 0:
        lbl = _plural(c.reply_comment_total, "reply", "replies")
        meta.append(f"{style.bold(_fmt_count(c.reply_comment_total))} {style.dim(lbl)}")
    lines = [line1, *body_lines, f"{pad}{sep.join(meta)}"]

    if replies:
        r_limit = max(30, text_w - 4)
        for rep in replies:
            r_author = f"@{rep.user.unique_id}" if (rep.user and rep.user.unique_id) else "(unknown)"
            r_raw = (rep.text or "").strip()
            r_text = _truncate(r_raw, r_limit) if r_raw else style.dim("(sticker/media)")
            r_likes = f"{_fmt_count(rep.digg_count)} {_plural(rep.digg_count, 'like')}"
            lines.append(
                f"{pad}  {style.dim('↳')} {style.cyan(r_author)}  {r_text}  {style.dim(f'({r_likes})')}"
            )

    return "\n".join(lines)


def _format_dm_card(
    m: DirectMessage,
    idx: int,
    *,
    index_width: int,
    style: _Style,
    max_width: int,
) -> str:
    num = style.dim(f"{idx:>{index_width}}.")
    pad = " " * (index_width + 2)
    sep = style.dim(_SEP)

    ts = _fmt_ts(m.create_time, with_time=True)
    sender = f"uid:{m.sender}" if m.sender else "unknown sender"
    conv = m.conversation_id or f"short:{m.conversation_short_id}"
    line1 = f"{num} {style.bold_cyan(sender)}{sep}{style.dim(ts)}{sep}{style.dim(conv)}"

    text = (m.text or "").strip()
    limit = max(36, max_width - len(pad))
    line2 = f"{pad}{_truncate(text, limit)}" if text else f"{pad}{style.dim(f'(type {m.message_type})')}"
    return f"{line1}\n{line2}"


def _format_download_video(v: Video, out: Path, style: _Style, width: int) -> str:
    size = _fmt_size(out.stat().st_size)
    sep = style.dim(_SEP)
    bits = [style.bold_cyan(f"@{v.author.unique_id}")]
    if v.created_at:
        bits.append(style.dim(v.created_at.strftime("%Y-%m-%d")))
    dur = _fmt_duration(v.video.duration if v.video else None)
    if dur:
        bits.append(style.dim(dur))
    if v.video and v.video.width and v.video.height:
        bits.append(style.dim(f"{v.video.width}×{v.video.height}"))

    lines = [
        _format_header("Saved video", size, style, width),
        sep.join(bits),
    ]
    cap = (v.desc or "").strip()
    if cap:
        lines.append(_truncate(cap, min(width, 84)))
    lines.append(f"{style.bold_green('✓')} {out}")
    return "\n".join(lines)


def _format_download_photo(
    v: Video, paths: list[Path], *, include_audio: bool, style: _Style, width: int
) -> str:
    sizes = [p.stat().st_size for p in paths]
    total = sum(sizes)
    slide_count = sum(1 for p in paths if p.suffix.lower() != ".mp3")
    parts = [f"{slide_count} {'slide' if slide_count == 1 else 'slides'}"]
    if include_audio and any(p.suffix.lower() == ".mp3" for p in paths):
        parts.append("+ audio")
    subtitle = f"{' '.join(parts)}  ·  {_fmt_size(total)} total"

    sep = style.dim(_SEP)
    meta = [style.bold_cyan(f"@{v.author.unique_id}")]
    if v.created_at:
        meta.append(style.dim(v.created_at.strftime("%Y-%m-%d")))

    lines = [
        _format_header("Saved photo carousel", subtitle, style, width),
        sep.join(meta),
    ]
    cap = (v.desc or "").strip() or (v.image_title or "").strip()
    if cap:
        lines.append(_truncate(cap, min(width, 84)))

    name_w = max((len(p.name) for p in paths), default=8)
    for p, sz in zip(paths, sizes, strict=True):
        lines.append(f"  {style.dim('•')} {p.name:<{name_w}}  {style.dim(_fmt_size(sz))}")
    lines.append(f"{style.bold_green('✓')} {paths[0].parent}/")
    return "\n".join(lines)


def _format_download_music(m: Music, out: Path, style: _Style, width: int) -> str:
    size = _fmt_size(out.stat().st_size)
    sep = style.dim(_SEP)
    title = m.title or f"music {m.id}"
    bits = [style.bold(title)]
    if m.author_name:
        bits.append(style.cyan(m.author_name))
    dur = _fmt_duration(m.duration)
    if dur:
        bits.append(style.dim(dur))

    return "\n".join([
        _format_header("Saved sound", size, style, width),
        sep.join(bits),
        f"{style.bold_green('✓')} {out}",
    ])


def _video_to_json_dict(v: Video) -> dict:
    d = v.model_dump(mode="json")
    d["url"] = v.url
    d["created_at"] = v.created_at.isoformat() if v.created_at else None
    return d


def _comment_to_json_dict(c: Comment, replies: list[Comment] | None = None) -> dict:
    d = c.model_dump(mode="json")
    if replies is not None:
        d["replies"] = [r.model_dump(mode="json") for r in replies]
    return d


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tiktokrapi",
        description="Modern instagrapi-style TikTok web API CLI.",
    )
    parser.add_argument("--settings", default="settings.json", help="Path to settings.json (default: settings.json)")
    parser.add_argument("--proxy", default=None, help="Optional HTTP(S) proxy URL")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI color output")

    sub = parser.add_subparsers(dest="command", required=True)

    p_login = sub.add_parser(
        "login",
        help="Log into TikTok (interactive picker, or: login qr|password|email|session|cdp)",
    )
    p_login.add_argument(
        "--save",
        default=None,
        help="Path to save session settings JSON (defaults to --settings / settings.json)",
    )
    login_sub = p_login.add_subparsers(dest="login_method", required=False)

    p_l_qr = login_sub.add_parser("qr", help="Pure-HTTP QR-code login (recommended)")
    p_l_qr.add_argument("--qr-out", default="tiktok_login_qr.png", help="Where to save QR PNG")
    p_l_qr.add_argument("--no-open", action="store_true", help="Do not auto-open the QR PNG")
    p_l_qr.add_argument("--timeout", type=float, default=180.0, help="Poll timeout in seconds")
    p_l_qr.add_argument("--save", dest="save_sub", default=None, help="Path to save settings JSON")

    p_l_pw = login_sub.add_parser("password", help="Username/email + password login")
    p_l_pw.add_argument("username", nargs="?", default=None, help="Email or username (prompts if omitted)")
    p_l_pw.add_argument(
        "--method",
        choices=("auto", "http", "browser"),
        default="auto",
        help="Login transport: auto (HTTP with browser fallback), http, or browser",
    )
    p_l_pw.add_argument("--save", dest="save_sub", default=None, help="Path to save settings JSON")

    p_l_email = login_sub.add_parser("email", help="Passwordless email verification-code login")
    p_l_email.add_argument("email", nargs="?", default=None, help="Email address (prompts if omitted)")
    p_l_email.add_argument("--save", dest="save_sub", default=None, help="Path to save settings JSON")

    p_l_sid = login_sub.add_parser("session", help="Authenticate using an existing sessionid cookie")
    p_l_sid.add_argument("sessionid", nargs="?", default=None, help="sessionid cookie (prompts masked if omitted)")
    p_l_sid.add_argument("--save", dest="save_sub", default=None, help="Path to save settings JSON")

    p_l_cdp = login_sub.add_parser("cdp", help="Import cookies from a running Chrome/Brave CDP session")
    p_l_cdp.add_argument("--cdp-url", default="http://127.0.0.1:9222", help="Chrome/Brave remote debugging URL")
    p_l_cdp.add_argument("--save", dest="save_sub", default=None, help="Path to save settings JSON")

    p_qr = sub.add_parser("login-qr", help="Alias for `tiktokrapi login qr`")
    p_qr.add_argument("--qr-out", default="tiktok_login_qr.png", help="Where to save QR PNG")
    p_qr.add_argument("--no-open", action="store_true", help="Do not auto-open the QR PNG")
    p_qr.add_argument("--timeout", type=float, default=180.0, help="Poll timeout in seconds")

    p_me = sub.add_parser("me", help="Show logged-in account profile")
    p_me.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON")

    p_user = sub.add_parser("user", help="Fetch user profile by @username")
    p_user.add_argument("username", help="TikTok handle (with or without @)")
    p_user.add_argument("--posts", type=int, default=0, help="Also list N latest videos (newest first)")
    p_user.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON")

    p_vid = sub.add_parser("video", help="Show detailed metadata for a TikTok video or photo post")
    p_vid.add_argument("target", help="Video ID, full URL, or vm.tiktok.com short link")
    p_vid.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON")

    p_cmts = sub.add_parser("comments", help="List comments on a TikTok video")
    p_cmts.add_argument("target", help="Video ID, full URL, or vm.tiktok.com short link")
    p_cmts.add_argument("--count", type=int, default=20, help="Number of comments to fetch")
    p_cmts.add_argument("--replies", action="store_true", help="Also fetch top replies per comment")
    p_cmts.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON")

    p_tag = sub.add_parser("hashtag", help="List videos under a #hashtag")
    p_tag.add_argument("tag", help="Hashtag name (with or without #) or challenge ID")
    p_tag.add_argument("--count", type=int, default=10, help="Number of videos")
    p_tag.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON")

    p_fyp = sub.add_parser("fyp", help="Browse the For You feed")
    p_fyp.add_argument("--count", type=int, default=10, help="Number of videos")
    p_fyp.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON")

    p_inbox = sub.add_parser("inbox", help="List recent direct messages (requires login)")
    p_inbox.add_argument("--limit", type=int, default=20, help="Maximum messages to display")
    p_inbox.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON")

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

    return parser


def _prompt_login_method(settings_path: str, style: _Style, width: int) -> str:
    print(
        _format_header("Login", f"session saves automatically to {settings_path}", style, width),
        flush=True,
    )
    for num, name, desc, badge in _LOGIN_MENU:
        tag = f"  {style.bold_green(f'[{badge}]')}" if badge else ""
        print(f"  {style.bold(num + '.')} {style.bold_cyan(f'{name:<9}')} {desc}{tag}", flush=True)
    print()
    while True:
        raw = input("Choose method [1-5, default 1]: ").strip().lower()
        chosen = _LOGIN_CHOICE_MAP.get(raw)
        if chosen:
            return chosen
        print(style.yellow("  Enter a number 1-5 or a method name (qr, password, email, session, cdp)."))


def _finish_login(cl: Client, settings_path: str, style: _Style) -> None:
    saved = cl.dump_settings(settings_path)
    uname = "?"
    try:
        info = cl.account_info().get("data") or {}
        uname = info.get("username") or "?"
    except Exception:
        pass
    print(f"\n{style.bold_green('✓')} Logged in as {style.bold_cyan(f'@{uname}')}")
    print(f"  {style.dim('Saved session ->')} {saved}")


def _do_login_qr(
    *,
    settings_path: str,
    proxy: str | None,
    qr_out: str,
    no_open: bool,
    timeout: float,
    style: _Style,
    width: int,
) -> int:
    print(_format_header("QR Login", "scan with the TikTok mobile app", style, width), flush=True)
    last_status: list[str | None] = [None]

    with Client(proxy=proxy) as cl:
        def _on_qr(qr) -> None:
            p = qr.save_png(qr_out)
            print(f"  {style.bold('QR file')}  {p}", flush=True)
            if not no_open and platform.system() == "Darwin":
                subprocess.run(["open", str(p)], check=False)

        def _on_status(status: str) -> None:
            if status == last_status[0]:
                return
            last_status[0] = status
            tag, msg = _QR_STATUS_LABELS.get(status, (status, status))
            badge = (
                style.bold_green(f"[{tag}]")
                if status == "confirmed"
                else style.yellow(f"[{tag}]")
                if status == "scanned"
                else style.red(f"[{tag}]")
                if status in ("expired", "refused")
                else style.cyan(f"[{tag}]")
            )
            print(f"  {badge} {msg}", flush=True)

        cl.login_qr(on_qr=_on_qr, on_status=_on_status, timeout=timeout)
        _finish_login(cl, settings_path, style)
    return 0


def _do_login_password(
    *,
    settings_path: str,
    proxy: str | None,
    username: str | None,
    method: str,
    style: _Style,
    width: int,
) -> int:
    print(_format_header("Password Login", f"transport: {method}", style, width), flush=True)
    user = (username or "").strip() or input("Email or username: ").strip()
    if not user:
        raise exceptions.LoginError("Username or email is required")
    pwd = getpass.getpass("Password: ")
    if not pwd:
        raise exceptions.LoginError("Password is required")

    with Client(proxy=proxy) as cl:
        cl.login(
            user,
            pwd,
            method=method,  # type: ignore[arg-type]
            verification_code_handler=lambda _: input("Verification code (email/2FA): ").strip(),
        )
        _finish_login(cl, settings_path, style)
    return 0


def _do_login_email(
    *,
    settings_path: str,
    proxy: str | None,
    email: str | None,
    style: _Style,
    width: int,
) -> int:
    print(_format_header("Email Code Login", "passwordless 6-digit code", style, width), flush=True)
    addr = (email or "").strip() or input("Email address: ").strip()
    if not addr:
        raise exceptions.LoginError("Email address is required")

    with Client(proxy=proxy) as cl:
        cl.login_email_code(
            addr,
            code_handler=lambda target: input(f"Enter 6-digit code sent to {target}: ").strip(),
        )
        _finish_login(cl, settings_path, style)
    return 0


def _do_login_session(
    *,
    settings_path: str,
    proxy: str | None,
    sessionid: str | None,
    style: _Style,
    width: int,
) -> int:
    print(_format_header("Session ID Login", "verify and save sessionid cookie", style, width), flush=True)
    sid = (sessionid or "").strip() or getpass.getpass("sessionid cookie: ").strip()
    if not sid:
        raise exceptions.AuthError("sessionid cannot be empty")

    with Client(proxy=proxy) as cl:
        cl.login_by_sessionid(sid)
        _finish_login(cl, settings_path, style)
    return 0


def _do_login_cdp(
    *,
    settings_path: str,
    proxy: str | None,
    cdp_url: str,
    style: _Style,
    width: int,
) -> int:
    print(_format_header("Browser CDP Login", cdp_url, style, width), flush=True)
    with Client.from_cdp(cdp_url, save_settings=settings_path, proxy=proxy) as cl:
        _finish_login(cl, settings_path, style)
    return 0


def _run(args: argparse.Namespace, style: _Style, width: int) -> int:
    if args.command == "login-qr":
        return _do_login_qr(
            settings_path=args.settings,
            proxy=args.proxy,
            qr_out=args.qr_out,
            no_open=args.no_open,
            timeout=args.timeout,
            style=style,
            width=width,
        )

    if args.command == "login":
        save_path = getattr(args, "save_sub", None) or getattr(args, "save", None) or args.settings
        method = args.login_method or _prompt_login_method(save_path, style, width)
        if method == "qr":
            return _do_login_qr(
                settings_path=save_path,
                proxy=args.proxy,
                qr_out=getattr(args, "qr_out", "tiktok_login_qr.png"),
                no_open=getattr(args, "no_open", False),
                timeout=getattr(args, "timeout", 180.0),
                style=style,
                width=width,
            )
        if method == "password":
            return _do_login_password(
                settings_path=save_path,
                proxy=args.proxy,
                username=getattr(args, "username", None),
                method=getattr(args, "method", "auto"),
                style=style,
                width=width,
            )
        if method == "email":
            return _do_login_email(
                settings_path=save_path,
                proxy=args.proxy,
                email=getattr(args, "email", None),
                style=style,
                width=width,
            )
        if method == "session":
            return _do_login_session(
                settings_path=save_path,
                proxy=args.proxy,
                sessionid=getattr(args, "sessionid", None),
                style=style,
                width=width,
            )
        if method == "cdp":
            return _do_login_cdp(
                settings_path=save_path,
                proxy=args.proxy,
                cdp_url=getattr(args, "cdp_url", "http://127.0.0.1:9222"),
                style=style,
                width=width,
            )
        raise exceptions.LoginError(f"Unknown login method: {method}")

    with _open_client(args.settings, args.proxy) as cl:
        if args.command == "me":
            me = cl.me()
            if args.as_json:
                out = me.model_dump(mode="json")
                out["url"] = me.url
                print(json.dumps(out, indent=2))
            else:
                print(_format_header("Account", "logged-in profile", style, width))
                print(_format_user_header(me, style, width))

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
                print(_format_user_header(u, style, width))
                if args.posts > 0:
                    print()
                    label = f"{len(posts)} {'post' if len(posts) == 1 else 'posts'} (newest first)"
                    print(_format_header("Latest posts", label, style, width))
                    if not posts:
                        print(style.dim("(no posts returned)"))
                    else:
                        idx_w = len(str(len(posts)))
                        cards = [
                            _format_video_card(
                                v, i, index_width=idx_w, show_author=False, style=style, max_width=width
                            )
                            for i, v in enumerate(posts, 1)
                        ]
                        print("\n\n".join(cards))

        elif args.command == "video":
            v = cl.video_info(args.target)
            if args.as_json:
                print(json.dumps(_video_to_json_dict(v), indent=2))
            else:
                print(_format_video_detail(v, style, width))

        elif args.command == "comments":
            video_id = cl.resolve_video_id(args.target)
            cmts = list(cl.iter_comments(video_id, amount=args.count))
            reply_map: dict[str, list[Comment]] = {}
            if args.replies:
                for cm in cmts:
                    if cm.reply_comment_total > 0:
                        reps, _, _ = cl.comment_replies(video_id, cm.cid, count=3)
                        reply_map[cm.cid] = reps
            if args.as_json:
                payload = [
                    _comment_to_json_dict(c, reply_map.get(c.cid) if args.replies else None)
                    for c in cmts
                ]
                print(json.dumps(payload, indent=2))
            else:
                label = f"{len(cmts)} {'comment' if len(cmts) == 1 else 'comments'} · video {video_id}"
                print(_format_header("Comments", label, style, width))
                if not cmts:
                    print(style.dim("(no comments)"))
                else:
                    idx_w = len(str(len(cmts)))
                    cards = [
                        _format_comment_card(
                            c,
                            i,
                            index_width=idx_w,
                            replies=reply_map.get(c.cid),
                            style=style,
                            max_width=width,
                        )
                        for i, c in enumerate(cmts, 1)
                    ]
                    print("\n\n".join(cards))

        elif args.command == "hashtag":
            clean_tag = args.tag.strip().lstrip("#")
            detail = cl.hashtag_detail(clean_tag) if not clean_tag.isdigit() else {}
            ch_info = detail.get("challengeInfo") or {}
            ch = ch_info.get("challenge") or {}
            ch_stats = ch_info.get("stats") or {}
            cid = str(ch.get("id") or clean_tag)
            title_tag = f"#{ch.get('title') or clean_tag}"
            vids = list(cl.iter_hashtag_videos(cid, amount=args.count))
            if args.as_json:
                print(
                    json.dumps(
                        {"hashtag": ch_info or {"id": cid}, "videos": [_video_to_json_dict(v) for v in vids]},
                        indent=2,
                    )
                )
            else:
                sub_bits = [f"{len(vids)} {'video' if len(vids) == 1 else 'videos'}"]
                if ch_stats.get("viewCount"):
                    sub_bits.append(f"{_fmt_count(int(ch_stats['viewCount']))} total views")
                if ch_stats.get("videoCount"):
                    sub_bits.append(f"{_fmt_count(int(ch_stats['videoCount']))} posts")
                print(_format_header(title_tag, "  ·  ".join(sub_bits), style, width))
                if not vids:
                    print(style.dim("(no videos)"))
                else:
                    idx_w = len(str(len(vids)))
                    cards = [
                        _format_video_card(
                            v, i, index_width=idx_w, show_author=True, style=style, max_width=width
                        )
                        for i, v in enumerate(vids, 1)
                    ]
                    print("\n\n".join(cards))

        elif args.command == "fyp":
            vids = cl.fyp(count=args.count)
            if args.count > 0:
                vids = vids[: args.count]
            if args.as_json:
                print(json.dumps([_video_to_json_dict(v) for v in vids], indent=2))
            else:
                label = f"{len(vids)} {'video' if len(vids) == 1 else 'videos'}"
                print(_format_header("For You", label, style, width))
                if not vids:
                    print(style.dim("(no videos)"))
                else:
                    idx_w = len(str(len(vids)))
                    cards = [
                        _format_video_card(
                            v, i, index_width=idx_w, show_author=True, style=style, max_width=width
                        )
                        for i, v in enumerate(vids, 1)
                    ]
                    print("\n\n".join(cards))

        elif args.command == "inbox":
            resp = cl.direct_inbox(limit=args.limit)
            msgs = [m for page in resp.inboxes for m in page.messages]
            msgs.sort(key=lambda m: m.create_time, reverse=True)
            if args.limit > 0:
                msgs = msgs[: args.limit]
            if args.as_json:
                payload = {
                    "status_code": resp.status_code,
                    "error_desc": resp.error_desc,
                    "inboxes": len(resp.inboxes),
                    "messages": [{**asdict(m), "text": m.text} for m in msgs],
                }
                print(json.dumps(payload, indent=2))
            else:
                label = f"{len(msgs)} {'message' if len(msgs) == 1 else 'messages'} · {len(resp.inboxes)} inboxes"
                print(_format_header("Direct Inbox", label, style, width))
                if not msgs:
                    print(style.dim("(no messages)"))
                else:
                    idx_w = len(str(len(msgs)))
                    cards = [
                        _format_dm_card(m, i, index_width=idx_w, style=style, max_width=width)
                        for i, m in enumerate(msgs, 1)
                    ]
                    print("\n\n".join(cards))

        elif args.command == "download":
            v = cl.video_info(args.target)
            out = cl.video_download(v.id, folder=args.out, video=v)
            print(_format_download_video(v, out, style, width))

        elif args.command == "photo":
            v = cl.video_info(args.target)
            paths = cl.photo_download(v.id, folder=args.out, include_audio=args.audio, video=v)
            print(_format_download_photo(v, paths, include_audio=args.audio, style=style, width=width))

        elif args.command == "transcript":
            v = cl.video_info(args.target)
            lang, vtt = cl.video_subtitles(v.id, language=args.lang, video=v)
            if args.vtt:
                print(vtt)
            else:
                text = parse_webvtt_transcript(vtt)
                if _is_tty():
                    print(_format_header("Transcript", f"@{v.author.unique_id}  ·  {lang}", style, width))
                    print(textwrap.fill(text, width=min(width, 84)))
                else:
                    print(text)

        elif args.command == "music":
            m = cl.music_info(args.music_id)
            out = cl.music_download(m.id, folder=args.out, music=m)
            print(_format_download_music(m, out, style, width))

        elif args.command == "search":
            if args.users:
                users, _, _ = cl.search_users_typed(args.keyword, count=args.count)
                if args.count > 0:
                    users = users[: args.count]
                if args.as_json:
                    print(json.dumps([{**u.model_dump(mode="json"), "url": u.url} for u in users], indent=2))
                else:
                    label = f"{len(users)} {'account' if len(users) == 1 else 'accounts'}"
                    print(_format_header(f'Search users "{args.keyword}"', label, style, width))
                    if not users:
                        print(style.dim("(no results)"))
                    else:
                        idx_w = len(str(len(users)))
                        cards = [
                            _format_user_card(
                                u, i, index_width=idx_w, style=style, max_width=width
                            )
                            for i, u in enumerate(users, 1)
                        ]
                        print("\n\n".join(cards))
            else:
                vids = list(cl.iter_search_videos(args.keyword, amount=args.count))
                if args.as_json:
                    print(json.dumps([_video_to_json_dict(v) for v in vids], indent=2))
                else:
                    label = f"{len(vids)} {'video' if len(vids) == 1 else 'videos'}"
                    print(_format_header(f'Search "{args.keyword}"', label, style, width))
                    if not vids:
                        print(style.dim("(no results)"))
                    else:
                        idx_w = len(str(len(vids)))
                        cards = [
                            _format_video_card(
                                v, i, index_width=idx_w, show_author=True, style=style, max_width=width
                            )
                            for i, v in enumerate(vids, 1)
                        ]
                        print("\n\n".join(cards))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    style = _Style(enabled=_use_color(args.no_color))
    width = _term_width()
    try:
        return _run(args, style, width)
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.", file=sys.stderr)
        return 130
    except exceptions.TikTokError as exc:
        err_style = _Style(enabled=not args.no_color and os.environ.get("NO_COLOR") is None and sys.stderr.isatty())
        print(f"{err_style.red('error:')} {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
