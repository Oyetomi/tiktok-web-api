"""Built-in command-line interface for tiktokrapi (stdlib only)."""
from __future__ import annotations

import argparse
import difflib
import getpass
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from collections.abc import Callable, Iterable
from dataclasses import asdict
from datetime import datetime
from functools import partial
from itertools import chain
from pathlib import Path
from typing import Any, NoReturn

from curl_cffi import CurlError

from . import Client, DirectEvent, LiveReconnect, __version__, exceptions
from ._ui import (
    UI,
    Row,
    Status,
    age,
    cell_width,
    clean,
    date,
    duration,
    file_size,
    local_time,
    plural,
    qr_modules,
    render_qr,
    truncate,
    wrap,
)
from ._ui import count as short
from .endpoints.interact import check_action_response, check_comment, check_like
from .im_proto import ConversationInfo, DirectMessage, IMResponse
from .mixins.feed import parse_webvtt_transcript
from .pacing import DAY, DEFAULT_LIMITS, HOUR, ActionPacer, clock_time
from .settings import ClientSettings
from .signer import Signer
from .types import (
    AccountAnalytics,
    AnalyticsPoint,
    AnalyticsShare,
    Comment,
    ExploreCategory,
    LiveRoom,
    Playlist,
    User,
    Video,
    VideoAnalytics,
)

DEFAULT_SETTINGS = "settings.json"
DEFAULT_QR_FILE = "tiktok_login_qr.png"
DEFAULT_APP_PORT = 8420  # always the same address, so the browser keeps your recent creators

ALL_CATEGORIES = "120"  # Explore's "All" category
VISIBILITY_MAP: dict[str, int] = {"public": 0, "friends": 1, "private": 2}

# (command, arguments, summary) — drives both the overview and each command's own help.
COMMANDS: dict[str, list[tuple[str, str, str]]] = {
    "Browse": [
        ("app", "", "Open creator reports and LIVE in your browser"),
        ("user", "<name>", "Show a profile (add --posts 5 for recent posts)"),
        ("video", "<link>", "Show the details of a post"),
        ("comments", "<link>", "Read comments (add --replies for threads)"),
        ("search", "<words>", "Find videos (--users, --live, or --suggest)"),
        ("hashtag", "<tag>", "List videos for a hashtag"),
        ("effect", "<link>", "Show an effect and the videos that use it"),
        ("fyp", "", "Show the For You feed"),
        ("explore", "", "Browse Explore feed (--category or --categories)"),
        ("live", "[target]", "LIVE status, --watch chat stream, --search, --check, --batch, --gifts"),
        ("playlist", "<target>", "Show @user playlists or videos in a playlist ID"),
        ("related", "<link>", "Show videos related to a post"),
        ("followers", "<name>", "List a user's followers"),
        ("following", "<name>", "List accounts a user follows"),
        ("liked", "<name>", "List a user's liked videos"),
        ("reposts", "<target>", "List a user's reposts (or --reposters for a video)"),
        ("saved", "", "List your saved/bookmarked videos"),
        ("following-feed", "", "Show the Following feed"),
    ],
    "Save": [
        ("download", "[link]", "Save a video or batch (--user/--hashtag/--playlist)"),
        ("photo", "<link>", "Save the photos from a carousel post"),
        ("music", "<id>", "Save a sound as MP3 (or --videos to list posts)"),
        ("transcript", "<link>", "Print what is said in a video"),
    ],
    "Actions (experimental)": [
        ("upload", "<files>", "Publish a video, or up to 35 photos as one post"),
        ("delete", "<link>", "Delete one of your videos"),
        ("visibility", "<link> <lvl>", "Change video visibility (public|friends|private)"),
        ("like", "<link>", "Like or --undo unlike a video"),
        ("favorite", "<link>", "Save or --undo unsave a video"),
        ("follow", "<name>", "Follow or --undo unfollow a user"),
        ("block", "<name>", "Block or --undo unblock a user"),
        ("comment", "<link> <text>", "Post a comment (or --reply-to <cid>)"),
        ("dm", "<action>", "Direct messages (list|read|watch|send|share|photo|react|recall|mark-read|typing|create|info)"),
    ],
    "Your account": [
        ("login", "[method]", "Log in and save the session"),
        ("me", "", "Show your profile"),
        ("privacy", "<level>", "Make your account private or public"),
        ("inbox", "", "Read recent direct messages"),
        ("notifications", "", "Show recent likes, comments, and new followers"),
        ("analytics", "[link]", "Show how your account or one of your posts is doing"),
        ("collections", "[target]", "List your collections, a @user's, or the videos in one"),
        ("follow-requests", "", "List, --accept, or --decline people who want to follow you"),
        ("blocked", "", "List accounts you have blocked"),
        ("limits", "", "Show how many actions you have left, and end a pause with --resume"),
        ("doctor", "", "Check Python, signer health, and session file"),
    ],
}
SUMMARIES = {name: summary for group in COMMANDS.values() for name, _, summary in group}

LOGIN_METHODS: list[tuple[str, str, str]] = [
    ("qr", "QR code", "Scan with the TikTok app (recommended)"),
    ("password", "Password", "Email or username, with 2FA if you use it"),
    ("email", "Email code", "Get a 6-digit code by email"),
    ("session", "Session ID", "Paste a sessionid cookie"),
    ("cdp", "Browser", "Copy the session from an open Chrome or Brave"),
]
LOGIN_ALIASES = {"": "qr", "pass": "password", "code": "email", "sessionid": "session",
                 "browser": "cdp", "chrome": "cdp", "brave": "cdp"}

EXAMPLES = (
    "tiktokrapi user khaby.lame --posts 5",
    'tiktokrapi search "street food" --count 20',
    "tiktokrapi download https://vm.tiktok.com/abc123/ --out videos",
)


class CLIError(Exception):
    """A problem to show the user, with an optional next step."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


# --- shared pieces --------------------------------------------------------------------------


def _handle(user: User | None) -> str:
    return f"@{clean(user.unique_id)}" if user and user.unique_id else "Unknown account"


def _caption(v: Video) -> str:
    return clean(v.desc) or clean(v.image_title)


def _length(v: Video) -> str:
    if v.is_photo:
        return f"{len(v.images)} {'pic' if len(v.images) == 1 else 'pics'}"
    return duration(v.video.duration if v.video else None)


def _media_facts(v: Video) -> list[str]:
    size = f"{v.video.width}×{v.video.height}" if v.video and v.video.width and not v.is_photo else ""
    return [f for f in (_length(v), size) if f]


def _links_with_handles(ui: UI, items: list[tuple[User, str, str]]) -> list[str]:
    """`@handle  link` lines for `(user, url, fallback)`, sized to sit under a table title."""
    room = ui.width - ui.table_indent(len(items)) - 2
    # On very narrow terminals a long name gives way to the post ID, which other commands need.
    handles = [truncate(_handle(user), room - len(alt)) if ui.tty else _handle(user) for user, _, alt in items]
    links = ui.links([(url, alt, room - cell_width(h)) for h, (_, url, alt) in zip(handles, items, strict=True)])
    return [f"{ui.accent(h)}  {link}".rstrip() for h, link in zip(handles, links, strict=True)]


def show_videos(ui: UI, title: str, note: str, videos: list[Video], *, author: bool = True) -> None:
    if author:
        below = _links_with_handles(ui, [(v.author, v.url, v.id) for v in videos])
    else:
        room = ui.width - ui.table_indent(len(videos))
        below = ui.links([(v.url, v.id, room) for v in videos])
    rows = []
    for v, line in zip(videos, below, strict=True):
        s, caption = v.stats, _caption(v)
        rows.append(Row(
            title=caption or "No caption",
            muted=not caption,
            cells=[short(s.play_count) if s else "–", short(s.digg_count) if s else "–",
                   short(s.comment_count) if s else "–", age(v.create_time), _length(v)],
            below=line,
        ))
    ui.table(title, note, [("Views", 4), ("Likes", 2), ("Comments", 0), ("Posted", 3), ("Length", 1)], rows)


def show_users(ui: UI, title: str, note: str, users: list[User]) -> None:
    below = _links_with_handles(ui, [(u, u.url, "") for u in users])
    ui.table(title, note, [("Followers", 1)], [
        Row(
            title=clean(u.nickname) or _handle(u),
            mark="✓" if u.verified else "",
            cells=[short(u.stats.follower_count) if u.stats else "–"],
            below=line,
        )
        for u, line in zip(users, below, strict=True)
    ])


def _list_videos(ui: UI, title: str, note: str, videos: list[Video], *, empty: str, author: bool = True) -> None:
    if videos:
        show_videos(ui, title, note, videos, author=author)
    else:
        ui.heading(title, note)
        ui.empty(empty)


def show_profile(ui: UI, u: User) -> None:
    name = clean(u.nickname) or _handle(u)
    print(ui.bold(name) + (f" {ui.accent('✓')}" if u.verified else ""))
    print(ui.dots(ui.accent(_handle(u)), ui.warn("Private account") if u.private_account else ""))
    print(ui.link(u.url, ui.width))
    if u.stats:
        s = u.stats
        items = [(s.follower_count, "followers"), (s.following_count, "following")]
        if s.heart_count > 0:  # TikTok sends 0 or an overflowed number for the largest accounts
            items.append((s.heart_count, "likes"))
        print()
        ui.stats([*items, (s.video_count, "videos")])
    if clean(u.signature):
        print()
        for line in (u.signature or "").splitlines():
            ui.paragraph(clean(line))


def show_video(ui: UI, v: Video) -> None:
    name = clean(v.author.nickname) or _handle(v.author)
    print(ui.bold(name) + (f" {ui.accent('✓')}" if v.author.verified else "") + f"  {ui.accent(_handle(v.author))}")
    print(ui.dim(" · ".join(f for f in (date(v.create_time), *_media_facts(v)) if f)))
    print()
    caption = _caption(v)
    if caption:
        ui.paragraph(caption)
    else:
        ui.empty("No caption")
    if v.stats:
        s = v.stats
        print()
        ui.stats([(s.play_count, "views"), (s.digg_count, "likes"), (s.comment_count, "comments"),
                  (s.share_count, "shares"), (s.collect_count, "saves")])

    room = ui.reading_width - 11
    fields = []
    if v.music and clean(v.music.title):
        sound = " – ".join(p for p in (clean(v.music.title), clean(v.music.author_name)) if p)
        sound_id = f"  {v.music.id}" if v.music.id else ""
        fields.append(("Sound", truncate(sound, room - len(sound_id)) + ui.dim(sound_id)))
    extra = [f"#{clean(h.name)}" for h in v.hashtags if h.name and f"#{h.name}".lower() not in caption.lower()]
    if extra:
        fields.append(("Tags", truncate(" ".join(extra), room)))
    if v.effects:
        more = f"  +{len(v.effects) - 1} more" if len(v.effects) > 1 else ""
        effect_id = f"  {v.effects[0].id}{more}"
        fields.append(("Effect", truncate(clean(v.effects[0].name), room - len(effect_id)) + ui.dim(effect_id)))
    languages = sorted({clean(s.language) for s in v.video.subtitles if s.language}) if v.video else []
    if languages:
        fields.append(("Subtitles", truncate(", ".join(languages), room)))
    fields.append(("Link", ui.link(v.url, ui.width - 11, fallback=v.id)))
    print()
    ui.fields(fields)


def show_comments(ui: UI, comments: list[Comment], replies: dict[str, list[Comment]]) -> None:
    for i, c in enumerate(comments):
        if i:
            print()
        tick = f" {ui.accent('✓')}" if c.user and c.user.verified else ""
        facts = [age(c.create_time)]
        if c.digg_count:
            facts.append(plural(c.digg_count, "like"))
        if c.reply_comment_total:
            facts.append(plural(c.reply_comment_total, "reply", "replies"))
        print(f"{ui.accent(_handle(c.user))}{tick}  {ui.dim(' · '.join(facts))}")
        if clean(c.text):
            ui.paragraph(clean(c.text))
        else:
            ui.empty("Sticker or image")
        shown = replies.get(c.cid, [])
        for r in shown:
            likes = f"  {ui.dim(plural(r.digg_count, 'like'))}" if r.digg_count else ""
            print(f"  {ui.dim('│')} {ui.accent(_handle(r.user))}{likes}")
            for line in wrap(clean(r.text), ui.reading_width - 4) or [ui.dim("Sticker or image")]:
                print(f"  {ui.dim('│')} {line}")
        hidden = c.reply_comment_total - len(shown)
        if shown and hidden > 0:
            print(f"  {ui.dim('│ ' + plural(hidden, 'more reply', 'more replies'))}")


def _message_json(m: DirectMessage) -> dict[str, Any]:
    data = asdict(m)
    data.pop("content_pb")  # raw bytes, which JSON cannot hold
    return {**data, "kind": m.kind, "text": m.text, "post_id": m.post_id}


def _message_text(m: DirectMessage) -> str:
    """Readable text, or "" for stickers and other structured messages."""
    if m.unsent:
        return "(unsent)"
    if m.kind == "post" and m.post_id:
        return f"Shared a post: https://www.tiktok.com/@/video/{m.post_id}"
    if m.kind == "picture":
        return "Sent a picture"
    text = clean(m.text)
    try:
        return "" if isinstance(json.loads(m.content), dict) and text == clean(m.content) else text
    except ValueError:
        return text


def show_inbox(ui: UI, messages: list[DirectMessage], own_id: str) -> None:
    """Conversations with the newest first; messages inside each read top to bottom."""
    groups: dict[str, list[DirectMessage]] = {}
    for m in sorted(messages, key=lambda m: m.create_time, reverse=True):
        groups.setdefault(m.conversation_id or str(m.conversation_short_id), []).append(m)
    for i, (conversation, group) in enumerate(groups.items()):
        others = {str(m.sender) for m in group if m.sender} - {own_id}
        if own_id and not others:  # only your own messages: the ID ends with both participants
            others = {p for p in conversation.split(":")[2:] if p != own_id}
        title = f"User {next(iter(others))}" if len(others) == 1 else "Group chat" if others else "Conversation"
        if not own_id and len(others) == 2:
            title = "Conversation"
        if i:
            print()
        print(f"{ui.bold(title)}  {ui.dim(age(group[0].create_time))}")
        for m in reversed(group):
            when = local_time(m.create_time)
            stamp = f"{when.day:>2} {when:%b %H:%M}" if when else " " * 12
            mine = bool(own_id) and str(m.sender) == own_id
            who = "You" if mine else "Them" if len(others) == 1 else f"…{str(m.sender)[-4:]}"
            lines = wrap(_message_text(m), ui.reading_width - 23) or [ui.dim("Not a text message")]
            print(f"  {ui.dim(stamp)}  {ui.accent(f'{who:<7}') if mine else f'{who:<7}'}{lines[0]}")
            for line in lines[1:]:
                print(" " * 23 + line)


def _chat_ids(chat: ConversationInfo) -> str:
    return f"{chat.conversation_id}  short ID {chat.conversation_short_id}"


def show_conversations(ui: UI, chats: list[ConversationInfo]) -> None:
    """Conversations with the two IDs that the other `dm` commands ask for."""
    if not chats:
        ui.heading("Conversations")
        ui.empty("No conversations found.")
        return
    rows = []
    for c in chats:
        name = clean(c.core_info.name) if c.core_info else ""
        rows.append(Row(title=name or ("Direct chat" if c.conversation_type == 1 else "Group chat"), muted=not name,
                        cells=[str(c.badge_count)], below=ui.dim(_chat_ids(c))))
    ui.table("Conversations", str(len(chats)), [("Unread", 1)], rows)


def _reactions(reactions: dict[str, list[int]]) -> str:
    return "  ".join(f"{clean(e)} {len(who)}" if len(who) > 1 else clean(e) for e, who in reactions.items())


def show_messages(ui: UI, messages: list[DirectMessage]) -> None:
    ui.heading("Messages", str(len(messages)))
    if not messages:
        ui.empty("No messages in this conversation.")
    for m in messages:
        print(f"  {ui.accent(str(m.sender))}  {ui.dim(f'{age(m.create_time)} · message {m.server_message_id}')}")
        for line in wrap(_message_text(m), ui.reading_width - 4) or [ui.dim("Not a text message")]:
            print(f"    {line}")
        if m.reactions:
            print(f"    {_reactions(m.reactions)}")


def show_saved(ui: UI, name: str, facts: str, details: list[str], caption: str = "") -> None:
    print(f"{ui.good('✓')} Saved {ui.bold(name)}  {ui.dim(facts)}")
    if any(details):
        print(f"  {ui.dots(*details)}")
    if caption:
        print(f"  {ui.dim(truncate(caption, ui.reading_width - 2))}")


def show_live_room(ui: UI, room: LiveRoom) -> None:
    who = _handle(room.owner)
    badge = ui.good("● LIVE") if room.is_live else ui.dim("○ Offline")
    print(f"{ui.bold(who)}  {badge}")
    if clean(room.title):
        ui.paragraph(clean(room.title))
    fields: list[tuple[str, str]] = []
    if room.room_id:
        fields.append(("Room ID", room.room_id))
    if room.is_live:
        fields.append(("Viewers", short(room.viewer_count)))
    if room.enter_count:
        fields.append(("Total visits", short(room.enter_count)))
    if room.start_time:
        fields.append(("Started", age(room.start_time)))
    if room.hls_url:
        fields.append(("HLS", ui.link(room.hls_url, ui.width - 13)))
    if room.url:
        fields.append(("Link", ui.link(room.url, ui.width - 13)))
    if fields:
        print()
        ui.fields(fields)


def show_live_rooms(ui: UI, title: str, rooms: list[LiveRoom]) -> None:
    if not rooms:
        ui.heading(title)
        ui.empty("No live streams found.")
        return
    rows = []
    for r in rooms:
        who = _handle(r.owner)
        link = ui.link(r.url, ui.width - ui.table_indent(len(rooms)) - len(who) - 4, fallback=r.room_id)
        rows.append(Row(
            title=clean(r.title) or "Untitled LIVE",
            muted=not clean(r.title),
            cells=[short(r.viewer_count), "LIVE" if r.is_live else "Off"],
            below=f"{ui.accent(who)}  {link}".rstrip(),
        ))
    ui.table(title, plural(len(rooms), "stream"), [("Viewers", 2), ("Status", 1)], rows)


def show_playlists(ui: UI, title: str, playlists: list[Playlist]) -> None:
    if not playlists:
        ui.heading(title)
        ui.empty("No playlists found.")
        return
    rows = [
        Row(
            title=clean(p.name) or f"Playlist {p.id}",
            cells=[short(p.video_count)],
            below=ui.dim(f"id {p.id}"),
        )
        for p in playlists
    ]
    ui.table(title, plural(len(playlists), "playlist"), [("Videos", 1)], rows)


def show_categories(ui: UI, categories: list[ExploreCategory]) -> None:
    rows = [
        Row(title=clean(c.name), cells=[str(c.type)])
        for c in categories
    ]
    ui.table("Explore categories", str(len(categories)), [("ID", 1)], rows)


def _live_json(r: LiveRoom) -> dict[str, Any]:
    created = r.created_at.isoformat() if r.created_at else None
    return {**r.model_dump(mode="json"), "is_live": r.is_live, "url": r.url, "created_at": created}


# --- commands -------------------------------------------------------------------------------


def _announce_waits(cl: Client, args: argparse.Namespace) -> Client:
    """Say why nothing is happening while an action waits for its turn."""
    ui: UI | None = getattr(args, "ui", None)
    pacer = getattr(cl, "actions", None)
    if ui is None or pacer is None:
        return cl

    def waiting(seconds: float) -> None:
        text = f"Waiting {seconds:.0f} s, to leave time between your account's actions…"
        if ui.status_line and ui.current is not None:
            ui.current.update(text)
        else:
            print(text, file=sys.stderr, flush=True)

    pacer.on_wait = waiting
    args.pacer = pacer
    return cl


def _open_client(args: argparse.Namespace) -> Client:
    path = Path(args.settings)
    if not path.exists():
        if args.settings != DEFAULT_SETTINGS:
            raise CLIError(f"There is no settings file at {path}.", f"Create it with: tiktokrapi login --save {path}")
        return _announce_waits(Client(proxy=args.proxy, delay_range=(0.4, 0.9)), args)
    try:
        return _announce_waits(Client.from_settings(path, proxy=args.proxy, delay_range=(0.4, 0.9)), args)
    except ValueError as exc:
        raise CLIError(f"{path} is not a valid settings file.", "Create a new one with: tiktokrapi login") from exc


def _collect(items: Iterable[Any], total: int, status: Status, noun: str) -> list[Any]:
    out: list[Any] = []
    for item in items:
        out.append(item)
        status.update(f"Loading {noun}… {len(out)}" + (f" of {total}" if total > 0 else ""))
    return out


def _json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _user_json(u: User) -> dict[str, Any]:
    return {**u.model_dump(mode="json"), "url": u.url}


def _video_json(v: Video) -> dict[str, Any]:
    created = v.created_at.isoformat() if v.created_at else None
    return {**v.model_dump(mode="json"), "url": v.url, "created_at": created}


def cmd_me(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Loading your profile…"), _open_client(args) as cl:
        user = cl.me()
    if args.as_json:
        _json(_user_json(user))
    else:
        show_profile(ui, user)


def cmd_user(args: argparse.Namespace, ui: UI) -> None:
    name = args.username.strip().lstrip("@")
    posts: list[Video] = []
    with ui.status(f"Loading @{name}…") as status, _open_client(args) as cl:
        try:
            user = cl.user_detail(unique_id=name)
        except exceptions.NotFound as exc:
            raise CLIError(f"There is no TikTok account called @{name}.",
                           f"Search for it with: tiktokrapi search {name} --users") from exc
        if args.posts > 0:
            found = cl.iter_user_posts(user.sec_uid, amount=args.posts, page_size=min(30, args.posts))
            posts = _collect(found, args.posts, status, "posts")
    if args.as_json:
        _json({"user": _user_json(user), "posts": [_video_json(v) for v in posts]})
        return
    show_profile(ui, user)
    if args.posts > 0:
        print()
        _list_videos(ui, "Latest posts", str(len(posts)), posts, author=False,
                     empty="This account is private." if user.private_account else "No posts found.")


def cmd_video(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Loading post…"), _open_client(args) as cl:
        video = cl.video_info(args.target)
    if args.as_json:
        _json(_video_json(video))
    else:
        show_video(ui, video)


def cmd_comments(args: argparse.Namespace, ui: UI) -> None:
    replies: dict[str, list[Comment]] = {}
    with ui.status("Loading comments…") as status, _open_client(args) as cl:
        video_id = cl.resolve_video_id(args.target)
        comments = _collect(cl.iter_comments(video_id, amount=args.count), args.count, status, "comments")
        threads = [c for c in comments if c.reply_comment_total > 0] if args.replies else []
        for i, c in enumerate(threads, 1):
            status.update(f"Loading replies… {i} of {len(threads)}")
            replies[c.cid] = cl.comment_replies(video_id, c.cid, count=3)[0]
    if args.as_json:
        _json([
            {**c.model_dump(mode="json"),
             **({"replies": [r.model_dump(mode="json") for r in replies.get(c.cid, [])]} if args.replies else {})}
            for c in comments
        ])
        return
    ui.heading("Comments", str(len(comments)))
    if comments:
        show_comments(ui, comments, replies)
    else:
        ui.empty("No comments on this post.")


def cmd_search(args: argparse.Namespace, ui: UI) -> None:
    title = f"“{clean(args.keyword)}”"
    if getattr(args, "suggest", False):
        with ui.status("Loading suggestions…"), _open_client(args) as cl:
            suggestions = cl.search_suggest(args.keyword)
        if args.as_json:
            _json([s.model_dump(mode="json") for s in suggestions])
            return
        ui.heading(title, plural(len(suggestions), "suggestion"))
        if suggestions:
            for s in suggestions:
                print(f"  {clean(s.content)}")
        else:
            ui.empty("No suggestions found.")
        return
    if getattr(args, "live", False):
        with ui.status("Searching LIVE streams…") as status, _open_client(args) as cl:
            rooms = _collect(cl.iter_search_live(args.keyword, amount=args.count), args.count, status, "streams")
        if args.as_json:
            _json([_live_json(r) for r in rooms])
            return
        show_live_rooms(ui, f"LIVE · {title}", rooms)
        return
    if args.users:
        with ui.status("Searching accounts…"), _open_client(args) as cl:
            users = cl.search_users_typed(args.keyword, count=args.count)[0]
        users = users[: args.count] if args.count > 0 else users
        if args.as_json:
            _json([_user_json(u) for u in users])
            return
        if users:
            show_users(ui, title, plural(len(users), "account"), users)
        else:
            ui.heading(title)
            ui.empty("No accounts found. Try a shorter name.")
        return
    with ui.status("Searching videos…") as status, _open_client(args) as cl:
        videos = _collect(cl.iter_search_videos(args.keyword, amount=args.count), args.count, status, "videos")
    if args.as_json:
        _json([_video_json(v) for v in videos])
        return
    _list_videos(ui, title, plural(len(videos), "video"), videos, empty="Nothing matched. Try different words.")


def cmd_hashtag(args: argparse.Namespace, ui: UI) -> None:
    tag = args.tag.strip().lstrip("#")
    with ui.status(f"Loading #{tag}…") as status, _open_client(args) as cl:
        info = {} if tag.isdigit() else cl.hashtag_detail(tag).get("challengeInfo") or {}
        challenge = info.get("challenge") or {}
        tag_id = str(challenge.get("id") or tag)
        videos = _collect(cl.iter_hashtag_videos(tag_id, amount=args.count), args.count, status, "videos")
    if args.as_json:
        _json({"hashtag": info or {"id": tag_id}, "videos": [_video_json(v) for v in videos]})
        return
    totals = {**(info.get("stats") or {}), **(info.get("statsV2") or {})}  # V2 has the real post count
    views, posts = int(totals.get("viewCount") or 0), int(totals.get("videoCount") or 0)
    note = " · ".join(f"{short(n)} {noun}" for n, noun in ((views, "views"), (posts, "posts")) if n)
    _list_videos(ui, f"#{clean(challenge.get('title')) or tag}", note, videos,
                 empty="TikTok returned no videos for this hashtag.")


def cmd_effect(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Finding effect…") as status, _open_client(args) as cl:
        effect = cl.effect_info(args.target)
        status.update("Loading videos…")
        videos = _collect(cl.iter_effect_videos(effect.id, amount=args.count), args.count, status, "videos")
    if args.as_json:
        _json({"effect": {**effect.model_dump(mode="json"), "url": effect.url}, "videos": [_video_json(v) for v in videos]})
        return
    facts = [f"by {_handle(effect.creator)}"] if effect.creator else []
    facts += [f"{short(n)} {noun}" for n, noun in ((effect.view_count, "views"), (effect.video_count, "posts")) if n]
    _list_videos(ui, clean(effect.name) or f"Effect {effect.id}", " · ".join(facts), videos,
                 empty="TikTok returned no videos for this effect.")


def cmd_fyp(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Loading your feed…"), _open_client(args) as cl:
        videos = cl.fyp(count=args.count)
    videos = videos[: args.count] if args.count > 0 else videos
    if args.as_json:
        _json([_video_json(v) for v in videos])
        return
    _list_videos(ui, "For You", plural(len(videos), "video"), videos,
                 empty="TikTok returned an empty feed. Try again in a moment.")


def cmd_inbox(args: argparse.Namespace, ui: UI) -> None:
    own_id = ""
    with ui.status("Loading messages…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        resp = cl.direct_inbox(limit=args.limit)
        if not args.as_json:
            try:
                account = cl.account_info().get("data") or {}
                own_id = str(account.get("user_id_str") or account.get("user_id") or "")
            except exceptions.TikTokError:
                pass  # only used to label your own messages
    messages = sorted((m for page in resp.inboxes for m in page.messages), key=lambda m: m.create_time, reverse=True)
    if not args.as_json:
        messages = [m for m in messages if m.visible]
    messages = messages[: args.limit] if args.limit > 0 else messages
    if args.as_json:
        _json({"status_code": resp.status_code, "error_desc": resp.error_desc, "inboxes": len(resp.inboxes),
               "messages": [_message_json(m) for m in messages]})
        return
    ui.heading("Inbox", plural(len(messages), "message"))
    if messages:
        show_inbox(ui, messages, own_id)
    else:
        ui.empty("No messages yet.")


def _load_archive(path: Path | None) -> set[str]:
    if path is None or not path.exists():
        return set()
    return {ln.strip() for ln in path.read_text().splitlines() if ln.strip()}


def _append_archive(path: Path | None, video_id: str) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{video_id}\n")


def cmd_download(args: argparse.Namespace, ui: UI) -> None:
    batch_sources = [
        bool(getattr(args, "user", None)),
        bool(getattr(args, "hashtag", None)),
        bool(getattr(args, "playlist", None)),
        bool(getattr(args, "from_file", None)),
    ]
    is_batch = any(batch_sources)
    if sum(batch_sources) > 1:
        raise CLIError("Choose only one batch source: --user, --hashtag, --playlist, or --from-file.")
    if not is_batch and not args.target:
        raise CLIError("Provide a video link/ID, or a batch source like --user @name.")

    if not is_batch:
        archive_path = Path(args.archive) if getattr(args, "archive", None) else None
        archived = _load_archive(archive_path)
        with ui.status("Finding video…") as status, _open_client(args) as cl:
            video = cl.video_info(args.target)
            if video.is_photo:
                raise CLIError("That post is a photo carousel, not a video.", f"Save it with: tiktokrapi photo {video.id}")
            if video.id in archived:
                if ui.tty:
                    print(ui.dim(f"Skipping {video.id} (already in {archive_path})"))
                return
            status.update(f"Downloading from {_handle(video.author)}…")
            if getattr(args, "skip_existing", False):
                path = cl.video_download(video.id, folder=args.out, video=video, overwrite=False)
            else:
                path = cl.video_download(video.id, folder=args.out, video=video)
            _append_archive(archive_path, video.id)
        if not ui.tty:
            print(path)
            return
        show_saved(ui, str(path), file_size(path.stat().st_size),
                   [ui.accent(_handle(video.author)), *map(ui.dim, _media_facts(video))], _caption(video))
        return

    # Batch download mode
    archive_path = Path(args.archive) if getattr(args, "archive", None) else None
    archived = _load_archive(archive_path)
    saved_paths: list[Path] = []
    skipped = 0
    failures: list[Exception] = []

    with ui.status("Collecting posts…") as status, _open_client(args) as cl:
        targets: list[Video | str] = []
        if args.user:
            targets = list(_collect(cl.iter_user_posts(args.user, amount=args.count), args.count, status, "posts"))
        elif args.hashtag:
            targets = list(_collect(cl.iter_hashtag_videos(args.hashtag, amount=args.count), args.count, status, "videos"))
        elif args.playlist:
            targets = list(_collect(cl.iter_playlist_videos(args.playlist, amount=args.count), args.count, status, "videos"))
        elif args.from_file:
            fp = Path(args.from_file)
            if not fp.exists():
                raise CLIError(f"URL file not found: {fp}")
            lines = [ln.strip() for ln in fp.read_text().splitlines() if ln.strip() and not ln.strip().startswith("#")]
            targets.extend(lines[: args.count] if args.count > 0 else lines)

        for idx, item in enumerate(targets, 1):
            try:
                vid = item if isinstance(item, Video) else cl.video_info(item)
                if vid.id in archived or vid.is_photo:
                    skipped += 1
                    continue
                status.update(f"Downloading {idx} of {len(targets)} ({vid.id})…")
                if getattr(args, "skip_existing", False):
                    out_path = cl.video_download(vid.id, folder=args.out, video=vid, overwrite=False)
                else:
                    out_path = cl.video_download(vid.id, folder=args.out, video=vid)
                saved_paths.append(out_path)
                archived.add(vid.id)
                _append_archive(archive_path, vid.id)
            except exceptions.TikTokError as exc:
                failures.append(exc)

    if not ui.tty:
        for p in saved_paths:
            print(p)
    elif saved_paths:
        note = f"{skipped} skipped" if skipped else ""
        print(f"{ui.good('✓')} Saved {ui.bold(plural(len(saved_paths), 'video'))}  {ui.dim(note)}".rstrip())
        for p in saved_paths:
            print(f"  {p}")
    elif not failures:
        ui.empty(f"Nothing new to save ({skipped} skipped)." if skipped else "No videos found.")
    if failures:
        raise CLIError(f"{len(failures)} of {plural(len(targets), 'video')} could not be saved.",
                       f"First problem: {_explain(failures[0], args)[0]}")


def cmd_photo(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Finding post…") as status, _open_client(args) as cl:
        post = cl.video_info(args.target)
        if not post.is_photo:
            raise CLIError("That post is a video, not a photo carousel.", f"Save it with: tiktokrapi download {post.id}")
        status.update(f"Downloading {plural(len(post.images), 'photo')}…")
        paths = cl.photo_download(post.id, folder=args.out, include_audio=args.audio, video=post)
    if not ui.tty:
        print("\n".join(map(str, paths)))
        return
    photos = [p for p in paths if p.suffix != ".mp3"]
    contents = plural(len(photos), "photo") + (" and the sound" if len(photos) < len(paths) else "")
    show_saved(ui, f"{paths[0].parent}/", file_size(sum(p.stat().st_size for p in paths)),
               [ui.accent(_handle(post.author)), ui.dim(contents)], _caption(post))


def cmd_music(args: argparse.Namespace, ui: UI) -> None:
    if getattr(args, "videos", False):
        with ui.status("Loading sound videos…") as status, _open_client(args) as cl:
            sound = cl.music_info(args.music_id)
            videos = _collect(
                cl.iter_music_videos(sound.id, amount=args.count), args.count, status, "videos"
            )
        if args.as_json:
            _json({"music": sound.model_dump(mode="json"), "videos": [_video_json(v) for v in videos]})
            return
        _list_videos(ui, clean(sound.title) or f"Sound {sound.id}", plural(len(videos), "video"), videos,
                     empty="No videos found for this sound.")
        return
    with ui.status("Finding sound…") as status, _open_client(args) as cl:
        sound = cl.music_info(args.music_id)
        status.update("Downloading sound…")
        path = cl.music_download(sound.id, folder=args.out, music=sound)
    if not ui.tty:
        print(path)
        return
    show_saved(ui, str(path), file_size(path.stat().st_size),
               [clean(sound.title), ui.dim(clean(sound.author_name)), ui.dim(duration(sound.duration))])


def cmd_explore(args: argparse.Namespace, ui: UI) -> None:
    if args.categories:
        with ui.status("Loading Explore categories…"), _open_client(args) as cl:
            cats = cl.explore_categories()
        if args.as_json:
            _json([c.model_dump(mode="json") for c in cats])
            return
        show_categories(ui, cats)
        return
    cat = args.category
    title = "Explore" if cat == ALL_CATEGORIES else f"Explore · {clean(cat)}"
    with ui.status("Loading Explore…"), _open_client(args) as cl:
        videos, _ = cl.explore(cat, count=args.count)
    videos = videos[: args.count] if args.count > 0 else videos
    if args.as_json:
        _json([_video_json(v) for v in videos])
        return
    _list_videos(ui, title, plural(len(videos), "video"), videos,
                 empty="TikTok returned no Explore videos for this category.")


def _live_event_json(ev: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "type": ev.kind, "method": ev.method, "msg_id": ev.msg_id, "is_history": ev.is_history,
    }
    if ev.chat is not None:
        out["chat"] = {
            "user": ev.chat.user.username if ev.chat.user else "",
            "nickname": ev.chat.user.nickname if ev.chat.user else "",
            "content": ev.chat.content,
        }
    elif ev.gift is not None:
        out["gift"] = {
            "user": ev.gift.from_user.username if ev.gift.from_user else "",
            "gift_id": ev.gift.gift_id,
            "name": ev.gift.name,
            "diamonds": ev.gift.total_diamonds,
            "final": ev.gift.is_final,
            "repeat_count": ev.gift.repeat_count,
            "combo_count": ev.gift.combo_count,
            "fan_ticket_count": ev.gift.fan_ticket_count,
        }
    elif ev.like is not None:
        out["like"] = {
            "user": ev.like.user.username if ev.like.user else "",
            "count": ev.like.count,
            "total": ev.like.total,
        }
    elif ev.member is not None:
        out["member"] = {
            "user": ev.member.user.username if ev.member.user else "",
            "count": ev.member.count,
            "action": ev.member.action_description,
        }
    elif ev.room_user_seq is not None:
        out["viewers"] = ev.room_user_seq.viewer_count
    elif ev.social is not None:
        out["social"] = {"user": ev.user.username, "action": ev.social.action}
    elif ev.control is not None:
        out["control"] = {"action": ev.control.action, "tips": ev.control.tips}
    return out


def _live_event_line(ui: UI, ev: Any) -> str:
    """One line for `live --watch`, or "" for events that have nothing to show."""
    who = f"@{clean(ev.user.username)}" if ev.user.username else "Someone"
    if ev.kind == "chat":
        return f"{ui.accent(who)}: {clean(ev.chat.content)}"
    if ev.kind == "gift":
        if not ev.gift.is_final:  # the same gift is reported again when its combo ends
            return ""
        name = clean(ev.gift.name) or f"gift #{ev.gift.gift_id}"
        times = f" ×{ev.gift.repeat_count}" if ev.gift.repeat_count > 1 else ""
        worth = f" ({plural(ev.gift.total_diamonds, 'diamond')})" if ev.gift.diamond_count else ""
        return f"{ui.good('GIFT')} {who} sent {name}{times}{worth}"
    if ev.kind == "like":
        return f"{ui.dim('LIKE')} {who} +{ev.like.count} (total {ev.like.total})"
    if ev.kind == "join":
        return f"{ui.dim('JOIN')} {who} ({ev.member.count} watching)"
    if ev.kind == "viewers":
        return f"{ui.dim('VIEWERS')} {ev.room_user_seq.viewer_count}"
    return {
        "follow": f"{ui.good('FOLLOW')} {who} followed the creator",
        "share": f"{ui.dim('SHARE')} {who} shared the LIVE",
        "pause": ui.dim("The LIVE is paused."),
        "resume": ui.dim("The LIVE is back."),
        "end": "The LIVE has ended.",
    }.get(ev.kind, "")


def cmd_app(args: argparse.Namespace, ui: UI) -> None:
    from .app import AppServer  # only this command needs a web server

    wanted = DEFAULT_APP_PORT if args.port is None else args.port
    try:
        server = AppServer(wanted, proxy=args.proxy)
    except (OSError, OverflowError) as exc:
        if args.port is not None:
            raise CLIError(f"Port {args.port} can't be used.", "Pick another one, or leave out --port.") from exc
        server = AppServer(proxy=args.proxy)  # the usual port is taken, so use any free one
    with server:
        print(f"{ui.good('✓')} The app is running at {ui.accent(server.url)}")
        print(ui.dim("  Only this computer can open it, and it never uses your login. Press Ctrl-C to stop."), flush=True)
        if not args.no_open:
            webbrowser.open(server.url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:  # the normal way to stop it
            print("\nStopped.")


def cmd_live(args: argparse.Namespace, ui: UI) -> None:
    count = 10 if args.count is None else args.count
    if args.watch:
        target = args.watch.strip()
        limit = max(0, args.count or 0)  # watching has no limit unless one is given

        def reconnecting(retry: LiveReconnect) -> None:
            print(f"Connection lost. Reconnecting (try {retry.attempt})…", file=sys.stderr, flush=True)

        with _open_client(args) as cl:
            events = iter(cl.stream_live_events(
                target, max_events=limit, duration_s=args.seconds, on_reconnect=reconnecting
            ))
            with ui.status(f"Joining the LIVE ({target})…"):
                first = next(events, None)
            if not args.as_json:
                ui.heading(f"LIVE · {clean(target)}", "" if limit or args.seconds else "Ctrl-C to stop")
                if first is None:
                    ui.empty("Nothing came through.")
            for ev in chain([] if first is None else [first], events):
                if args.as_json:
                    print(json.dumps(_live_event_json(ev), ensure_ascii=False), flush=True)
                elif line := _live_event_line(ui, ev):
                    print(f"  {line}", flush=True)
        return
    if args.check:
        ids = [x.strip() for x in args.check.split(",") if x.strip()]
        with ui.status("Checking LIVE room status…"), _open_client(args) as cl:
            alive = cl.live_check_alive(ids)
        if args.as_json:
            _json(alive)
            return
        ui.heading("LIVE check", plural(len(alive), "room"))
        for rid, is_up in alive.items():
            badge = ui.good("LIVE") if is_up else ui.dim("offline")
            print(f"  {rid}  {badge}")
        return
    if args.batch:
        ids = [x.strip() for x in args.batch.split(",") if x.strip()]
        with ui.status("Loading LIVE rooms…"), _open_client(args) as cl:
            rooms_map = cl.live_rooms_info(ids)
        if args.as_json:
            _json({rid: _live_json(r) for rid, r in rooms_map.items()})
            return
        show_live_rooms(ui, "LIVE rooms", list(rooms_map.values()))
        return
    if args.gifts:
        with ui.status(f"Loading gifts for room {args.gifts}…"), _open_client(args) as cl:
            gifts = cl.live_gift_list(args.gifts)
        gifts = gifts[:count] if count > 0 else gifts
        if args.as_json:
            _json([g.model_dump(mode="json") for g in gifts])
            return
        ui.heading(f"LIVE gifts · {args.gifts}", plural(len(gifts), "gift"))
        for g in gifts:
            print(f"  {g.id:<8} {clean(g.name):<28} {ui.dim(f'{g.diamond_count} diamonds')}")
        return
    if args.search:
        with ui.status("Searching LIVE streams…") as status, _open_client(args) as cl:
            rooms = _collect(cl.iter_search_live(args.search, amount=count), count, status, "streams")
        if args.as_json:
            _json([_live_json(r) for r in rooms])
            return
        show_live_rooms(ui, f"LIVE · “{clean(args.search)}”", rooms)
        return
    if not args.target:
        raise CLIError("Provide a @username or numeric room ID, or use --search/--check/--batch/--gifts.")
    target = args.target.strip()
    with ui.status(f"Checking LIVE ({target})…"), _open_client(args) as cl:
        room = cl.live_room_info(target) if target.isdigit() else cl.live_user_room(target)
    if args.as_json:
        _json(_live_json(room))
        return
    show_live_room(ui, room)


def cmd_playlist(args: argparse.Namespace, ui: UI) -> None:
    target = args.target.strip()
    if target.isdigit():
        with ui.status(f"Loading playlist {target}…") as status, _open_client(args) as cl:
            videos = _collect(cl.iter_playlist_videos(target, amount=args.count), args.count, status, "videos")
        if args.as_json:
            _json([_video_json(v) for v in videos])
            return
        _list_videos(ui, f"Playlist {target}", plural(len(videos), "video"), videos,
                     empty="No videos found in this playlist.")
        return
    handle = target.lstrip("@")
    with ui.status(f"Loading playlists for @{handle}…") as status, _open_client(args) as cl:
        playlists = _collect(cl.iter_user_playlists(handle, amount=args.count), args.count, status, "playlists")
    if args.as_json:
        _json([p.model_dump(mode="json") for p in playlists])
        return
    show_playlists(ui, f"Playlists · @{handle}", playlists)


def cmd_related(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Loading related videos…"), _open_client(args) as cl:
        videos = cl.related(args.target, count=args.count)
    videos = videos[: args.count] if args.count > 0 else videos
    if args.as_json:
        _json([_video_json(v) for v in videos])
        return
    _list_videos(ui, "Related videos", plural(len(videos), "video"), videos,
                 empty="No related videos returned.")


def cmd_followers(args: argparse.Namespace, ui: UI) -> None:
    name = args.username.strip().lstrip("@")
    with ui.status(f"Loading followers of @{name}…") as status, _open_client(args) as cl:
        users = _collect(cl.iter_user_followers(name, amount=args.count), args.count, status, "followers")
    if args.as_json:
        _json([_user_json(u) for u in users])
        return
    if users:
        show_users(ui, f"Followers · @{name}", plural(len(users), "account"), users)
    else:
        ui.heading(f"Followers · @{name}")
        ui.empty("No followers returned (the list may be private).")


def cmd_following(args: argparse.Namespace, ui: UI) -> None:
    name = args.username.strip().lstrip("@")
    with ui.status(f"Loading accounts @{name} follows…") as status, _open_client(args) as cl:
        users = _collect(cl.iter_user_following(name, amount=args.count), args.count, status, "accounts")
    if args.as_json:
        _json([_user_json(u) for u in users])
        return
    if users:
        show_users(ui, f"Following · @{name}", plural(len(users), "account"), users)
    else:
        ui.heading(f"Following · @{name}")
        ui.empty("No accounts returned (the list may be private).")


def cmd_liked(args: argparse.Namespace, ui: UI) -> None:
    name = args.username.strip().lstrip("@")
    with ui.status(f"Loading liked videos of @{name}…") as status, _open_client(args) as cl:
        videos = _collect(cl.iter_user_liked(name, amount=args.count), args.count, status, "videos")
    if args.as_json:
        _json([_video_json(v) for v in videos])
        return
    _list_videos(ui, f"Liked · @{name}", plural(len(videos), "video"), videos,
                 empty="No liked videos returned (likes may be private).")


def cmd_reposts(args: argparse.Namespace, ui: UI) -> None:
    if args.reposters:
        with ui.status("Loading reposters…") as status, _open_client(args) as cl:
            users = _collect(cl.iter_video_reposters(args.username, amount=args.count), args.count, status, "users")
        if args.as_json:
            _json([_user_json(u) for u in users])
            return
        if users:
            show_users(ui, "Reposters", plural(len(users), "account"), users)
        else:
            ui.heading("Reposters")
            ui.empty("No reposters returned for this video.")
        return
    name = args.username.strip().lstrip("@")
    with ui.status(f"Loading reposts of @{name}…") as status, _open_client(args) as cl:
        videos = _collect(cl.iter_user_reposts(name, amount=args.count), args.count, status, "videos")
    if args.as_json:
        _json([_video_json(v) for v in videos])
        return
    _list_videos(ui, f"Reposts · @{name}", plural(len(videos), "video"), videos,
                 empty="No reposted videos returned.")


def cmd_saved(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Loading your saved videos…") as status, _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        videos = _collect(cl.iter_user_saved(amount=args.count), args.count, status, "videos")
    if args.as_json:
        _json([_video_json(v) for v in videos])
        return
    _list_videos(ui, "Saved", plural(len(videos), "video"), videos, empty="No saved videos found.")


def cmd_following_feed(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Loading Following feed…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        videos = cl.following_feed(count=args.count)
    videos = videos[: args.count] if args.count > 0 else videos
    if args.as_json:
        _json([_video_json(v) for v in videos])
        return
    _list_videos(ui, "Following feed", plural(len(videos), "video"), videos,
                 empty="No videos returned from the Following feed.")


def show_users_or_empty(ui: UI, title: str, users: list[User], *, noun: str, empty: str) -> None:
    if users:
        show_users(ui, title, plural(len(users), noun), users)
    else:
        ui.heading(title)
        ui.empty(empty)


MISSING_FIGURES = {
    "not_ready": "not ready yet",
    "not_enough_followers": "needs more followers",
    "not_enough_data": "not enough data yet",
}


def _by_period(points: list[AnalyticsPoint], days: int) -> list[tuple[str, float | None, str]]:
    """Group daily points so that every period fits on one screen: days, weeks, or months."""
    size = {7: 1, 28: 7, 60: 10}.get(days, 0)
    groups: dict[Any, list[AnalyticsPoint]] = {}
    for i, p in enumerate(points):
        groups.setdefault(i // size if size else (p.time.year, p.time.month), []).append(p)
    items: list[tuple[str, float | None, str]] = []
    for group in groups.values():
        first, last = group[0].time, group[-1].time
        label = f"{first:%b %Y}" if not size else f"{first.day} {first:%b}"
        if size > 1:
            label += f" – {last.day} {last:%b}"
        known = [p.value for p in group if p.value is not None]
        items.append((label, sum(known), short(int(sum(known)))) if known else (label, None, "not ready yet"))
    return items


def _percent(share: float) -> str:
    if share < 0.01:
        return "<1%"
    return ">99%" if 0.995 <= share < 1 else f"{share:.0%}"


def _show_shares(ui: UI, sections: list[tuple[str, str, list[AnalyticsShare]]], missing: dict[str, str]) -> None:
    absent = []
    for title, field, shares in sections:
        shown = sorted((s for s in shares if s.share > 0), key=lambda s: -s.share)[:8]
        if shown:
            print()
            ui.bars(title, [(clean(s.name), s.share, _percent(s.share)) for s in shown])
        else:
            reason = MISSING_FIGURES.get(missing.get(field, "not_enough_data"), "not available")
            absent.append((title, ui.dim(reason)))
    if absent:
        print()
        ui.fields(absent)


def show_account_analytics(ui: UI, a: AccountAnalytics) -> None:
    ui.heading("Your analytics", f"last {a.days} days")
    ui.stats([
        (int(a.views.total or 0), "views"),
        (int(a.profile_views.total or 0), "profile views"),
        (int(a.likes.total or 0), "likes"),
        (int(a.comments.total or 0), "comments"),
        (int(a.shares.total or 0), "shares"),
        (a.followers, "followers now"),
    ])
    if a.views.points:
        print()
        ui.bars("Views", _by_period(a.views.points, a.days))
    _show_shares(ui, [
        ("Where views come from", "traffic_sources", a.traffic_sources),
        ("Follower gender", "follower_genders", a.follower_genders),
        ("Follower age", "follower_ages", a.follower_ages),
        ("Follower country", "follower_countries", a.follower_countries),
    ], a.unavailable)


def show_video_analytics(ui: UI, a: VideoAnalytics) -> None:
    v = a.video
    ui.heading(truncate(_caption(v) or "Untitled post", ui.reading_width - 20), date(v.create_time))
    stats: list[tuple[int | None, str]] = [(a.views, "views")]
    if v.stats:
        stats += [(v.stats.digg_count, "likes"), (v.stats.comment_count, "comments"), (v.stats.share_count, "shares")]
    ui.stats([*stats, (a.new_followers, "new followers")])
    watch = [
        ("Average watch time", None if a.average_watch_seconds is None else f"{a.average_watch_seconds:.1f}s"),
        ("Total watch time", None if a.total_watch_seconds is None else duration(round(a.total_watch_seconds)) or "0:00"),
        ("Watched to the end", None if a.finish_rate is None else f"{a.finish_rate:.0%}"),
    ]
    print()
    ui.fields([(label, value or ui.dim("not available")) for label, value in watch])
    _show_shares(ui, [
        ("Where views come from", "traffic_sources", a.traffic_sources),
        ("Search terms", "search_terms", a.search_terms),
        ("Viewer gender", "viewer_genders", a.viewer_genders),
        ("Viewer age", "viewer_ages", a.viewer_ages),
        ("Viewer country", "viewer_countries", a.viewer_countries),
    ], a.unavailable)


def cmd_analytics(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Loading analytics…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        if args.target:
            try:
                post = cl.video_analytics(args.target)
            except exceptions.NotFound as exc:
                raise CLIError("TikTok has no analytics for that post.",
                               "You can only see analytics for posts on your own account.") from exc
        else:
            account = cl.account_analytics(days=args.days)
    if args.target:
        if args.as_json:
            _json({**post.model_dump(mode="json"), "video": _video_json(post.video)})
        else:
            show_video_analytics(ui, post)
    elif args.as_json:
        _json(account.model_dump(mode="json"))
    else:
        show_account_analytics(ui, account)


def cmd_collections(args: argparse.Namespace, ui: UI) -> None:
    target = (args.target or "").strip()
    if target.isdigit():
        with ui.status("Loading the collection…") as status, _open_client(args) as cl:
            videos = _collect(cl.iter_collection_videos(target, amount=args.count), args.count, status, "videos")
        if args.as_json:
            _json([_video_json(v) for v in videos])
            return
        _list_videos(ui, f"Collection {target}", plural(len(videos), "video"), videos,
                     empty="No videos found in this collection.")
        return
    handle = target.lstrip("@")
    with ui.status("Loading collections…") as status, _open_client(args) as cl:
        if not handle and not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        found = _collect(cl.iter_user_collections(handle or None, amount=args.count), args.count, status, "collections")
    if args.as_json:
        _json([c.model_dump(mode="json") for c in found])
        return
    title = f"Collections · @{handle}" if handle else "Your collections"
    if not found:
        ui.heading(title)
        ui.empty("No public collections." if handle else "No collections yet.")
        return
    ui.table(title, plural(len(found), "collection"), [("Videos", 1)], [
        Row(
            title=clean(c.name) or f"Collection {c.id}",
            cells=[short(c.video_count)],
            below=ui.dots(ui.dim(f"id {c.id}"), "" if c.is_public else ui.dim("private")),
        )
        for c in found
    ])


def cmd_blocked(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Loading blocked accounts…") as status, _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        users = _collect(cl.iter_blocked_users(amount=args.count), args.count, status, "accounts")
    if args.as_json:
        _json([_user_json(u) for u in users])
        return
    show_users_or_empty(ui, "Blocked accounts", users, noun="account", empty="You haven't blocked anyone.")


def cmd_block(args: argparse.Namespace, ui: UI) -> None:
    name = args.username.strip().lstrip("@")
    with ui.status("Unblocking…" if args.undo else "Blocking…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        data = cl.unblock(name) if args.undo else cl.block(name)
    _finish_action(ui, f"{'Unblocked' if args.undo else 'Blocked'} @{name}", data, as_json=args.as_json)


def cmd_privacy(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Changing your privacy…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        data = cl.set_private(args.level == "private")
    _finish_action(ui, f"Your account is now {args.level}", data, as_json=args.as_json)


def cmd_follow_requests(args: argparse.Namespace, ui: UI) -> None:
    if args.accept or args.decline:
        name = (args.accept or args.decline).strip().lstrip("@")
        with ui.status("Answering the follow request…"), _open_client(args) as cl:
            if not cl.http.is_logged_in:
                raise exceptions.AuthError("Not logged in")
            data = cl.accept_follow_request(name) if args.accept else cl.decline_follow_request(name)
        _finish_action(ui, f"{'Accepted' if args.accept else 'Declined'} @{name}", data, as_json=args.as_json)
        return
    with ui.status("Loading follow requests…") as status, _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        users = _collect(cl.iter_follow_requests(amount=args.count), args.count, status, "requests")
    if args.as_json:
        _json([_user_json(u) for u in users])
        return
    show_users_or_empty(ui, "Follow requests", users, noun="request", empty="No one is waiting for your approval.")


# TikTok reports about 150 overlapping groups; these are the ones with a clear meaning.
NOTICE_GROUPS = {3: "Likes", 2: "Comments", 7: "New followers", 6: "Mentions", 1: "From TikTok"}
NOTICE_LABELS = {"digg": "Like", "comment": "Comment", "follow": "New follower", "at": "Mention"}


def _describe_notice(notice: dict[str, Any]) -> tuple[str, str, str]:
    """`(label, who, text)`. Each notification carries one block named after what happened."""
    for key, label in NOTICE_LABELS.items():
        block = notice.get(key)
        if not isinstance(block, dict):
            continue
        nested = block.get("comment")
        comment: dict[str, Any] = nested if isinstance(nested, dict) else {}
        user = block.get("from_user") or block.get("user_info") or comment.get("user") or {}
        others = max(len(user), block.get("merge_count") or 0) - 1 if isinstance(user, list) else 0
        user = user[0] if isinstance(user, list) and user else user
        handle, name = (clean(user.get(k)) for k in ("unique_id", "nickname")) if isinstance(user, dict) else ("", "")
        who = f"@{handle}" if handle else name
        if who and others > 0:
            who += f" and {plural(others, 'other')}"
        return label, who, clean(comment.get("text") or (block.get("aweme") or {}).get("desc"))
    return "Other", "", ""


def cmd_notifications(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Loading notifications…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        data = cl.notification_counts() if args.counts else cl.notifications()
    if args.as_json:
        _json(data)
        return
    if args.counts:
        counts = {e.get("group"): e.get("count") for e in (data.get("notice_count") or []) if isinstance(e, dict)}
        unread = [(name, str(counts[group])) for group, name in NOTICE_GROUPS.items() if counts.get(group)]
        ui.heading("Unread notifications")
        if unread:
            ui.fields(unread)
        else:
            ui.empty("Nothing unread.")
        return
    groups = data.get("notice_lists") or []
    items = [n for g in groups if isinstance(g, dict) for n in (g.get("notice_list") or [])]
    ui.heading("Notifications", str(len(items)))
    if not items:
        ui.empty("No notifications yet.")
        return
    for n in items:
        label, who, text = _describe_notice(n)
        when = f"{age(n.get('create_time')):>4}"
        print(f"  {ui.dim(when)}  {label:<13}"
              f"{ui.dots(ui.accent(who) if who else '', truncate(text, ui.reading_width - 40))}".rstrip())


def _finish_action(
    ui: UI, done: str, data: dict[str, Any], *, as_json: bool,
    check: Callable[[dict[str, Any]], object] = check_action_response,
) -> None:
    """Report an action, and fail the command if TikTok rejected or ignored it."""
    if as_json:
        _json(data)
    check(data)
    if not as_json:
        print(f"{ui.good('✓')} {done}")


def cmd_like(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Unliking…" if args.undo else "Liking…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        data = cl.unlike(args.target) if args.undo else cl.like(args.target)
    _finish_action(ui, "Unliked video" if args.undo else "Liked video", data, as_json=args.as_json,
                   check=partial(check_like, liked=not args.undo))


def cmd_favorite(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Unsaving…" if args.undo else "Saving…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        data = cl.unfavorite(args.target) if args.undo else cl.favorite(args.target)
    _finish_action(ui, "Removed from favorites" if args.undo else "Added to favorites", data, as_json=args.as_json)


def cmd_follow(args: argparse.Namespace, ui: UI) -> None:
    name = args.username.strip().lstrip("@")
    with ui.status(f"{'Unfollowing' if args.undo else 'Following'} @{name}…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        data = cl.unfollow(name, check=True) if args.undo else cl.follow(name, check=True)
    _finish_action(ui, f"{'Unfollowed' if args.undo else 'Followed'} @{name}", data, as_json=args.as_json)


def cmd_comment(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Posting comment…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        data = cl.comment(args.target, args.text, reply_id=args.reply_to)
    _finish_action(ui, "Posted reply" if args.reply_to else "Posted comment", data, as_json=args.as_json,
                   check=check_comment)


def cmd_delete(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Deleting video…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        data = cl.delete_video(args.target)
    _finish_action(ui, "Deleted video", data, as_json=args.as_json)


def cmd_visibility(args: argparse.Namespace, ui: UI) -> None:
    vis_int = VISIBILITY_MAP[args.level]
    with ui.status(f"Setting visibility to {args.level}…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        data = cl.visibility(args.target, visibility=vis_int)
    _finish_action(ui, f"Updated visibility to {args.level}", data, as_json=args.as_json)


PHOTO_TYPES = {".jpg", ".jpeg", ".png", ".webp"}


def cmd_upload(args: argparse.Namespace, ui: UI) -> None:
    vis_int = VISIBILITY_MAP[args.visibility]
    photos = [f for f in args.files if Path(f).suffix.lower() in PHOTO_TYPES]
    if photos and len(photos) < len(args.files):
        raise CLIError("A post can have photos or one video, not both.")
    if photos:
        noun = plural(len(photos), "photo")
        with ui.status(f"Uploading {noun}…") as status, _open_client(args) as cl:
            if not cl.http.is_logged_in:
                raise exceptions.AuthError("Not logged in")
            data = cl.photo_upload(
                photos,
                caption=args.caption,
                title=args.title,
                cover=args.cover - 1,
                music=args.sound,
                auto_tags=args.auto_tags,
                visibility=vis_int,
                allow_comment=not args.no_comment,
                schedule_time=args.schedule,
                progress_callback=lambda done, total: status.update(f"Uploaded {done} of {plural(total, 'photo')}…"),
            )
        _finish_action(ui, f"Published {noun}", data, as_json=args.as_json)
        return
    if len(args.files) > 1:
        raise CLIError("Upload one video at a time.")
    if args.title or args.sound or args.cover != 1:
        raise CLIError("--title, --sound, and --cover are only for photo posts.")
    args.file = args.files[0]
    with ui.status(f"Uploading {args.file}…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        data = cl.upload(
            args.file,
            caption=args.caption,
            auto_tags=args.auto_tags,
            visibility=vis_int,
            allow_comment=not args.no_comment,
            allow_duet=not args.no_duet,
            allow_stitch=not args.no_stitch,
            schedule_time=args.schedule,
            poster_delay=args.poster_delay,
        )
    _finish_action(ui, f"Uploaded {args.file}", data, as_json=args.as_json)


def _finish_dm(ui: UI, resp: IMResponse, done: str, *, as_json: bool, **extra: Any) -> None:
    """Report a direct message request, and fail the command if TikTok refused it."""
    if as_json:
        _json({"cmd": resp.cmd, "status_code": resp.status_code, "error_desc": resp.error_desc, **extra})
    if resp.status_code != 0:
        reason = clean(resp.error_desc)
        raise CLIError(f"TikTok refused this request{f': {reason}' if reason else ''} (code {resp.status_code}).")
    if done and not as_json:
        print(f"{ui.good('✓')} {done}")


def _maybe_dict(value: Any) -> dict[str, Any] | None:
    return asdict(value) if value else None


def _direct_event_json(ev: DirectEvent) -> dict[str, Any]:
    data = asdict(ev)
    data.pop("key")
    data["message"] = _message_json(ev.message) if ev.message is not None else None
    return data


def _direct_event_line(ui: UI, ev: DirectEvent) -> str:
    who = "You" if ev.from_me else f"User {ev.sender}"
    if ev.kind == "typing":
        return ui.dim(f"{who} is typing…")
    if ev.kind == "unsent":
        return ui.dim(f"{who} unsent a message")
    if ev.kind == "reaction":
        now = _reactions(ev.reactions)
        return f"{who} {'reacted' if now else 'removed a reaction'}{f'  {now}' if now else ''}"
    words = _message_text(ev.message) if ev.message else ""
    note = f"  {ui.dim('message request')}" if ev.is_request else ""
    return f"{ui.accent(who)}  {words or ui.dim('Not a text message')}{note}"


def _watch_messages(args: argparse.Namespace, ui: UI) -> None:
    def reconnecting(retry: LiveReconnect) -> None:
        print(f"Connection lost. Reconnecting (try {retry.attempt})…", file=sys.stderr, flush=True)

    with _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        if not args.as_json:
            ui.heading("New messages", "" if args.count or args.seconds else "Ctrl-C to stop")
        for ev in cl.stream_direct_events(
            include_own=args.own, max_events=max(0, args.count), duration_s=args.seconds,
            on_reconnect=reconnecting,
        ):
            if args.as_json:
                print(json.dumps(_direct_event_json(ev), ensure_ascii=False), flush=True)
            else:
                stamp = f"{datetime.now():%H:%M}"
                print(f"  {ui.dim(stamp)}  {_direct_event_line(ui, ev)}", flush=True)


def cmd_dm(args: argparse.Namespace, ui: UI) -> None:
    action, as_json = args.dm_action, args.as_json
    if not action:
        raise CLIError(
            "Choose a DM action: list, read, watch, send, share, photo, react, recall, mark-read, "
            "typing, create, or info.",
            "See: tiktokrapi dm --help",
        )
    if action == "watch":
        _watch_messages(args, ui)
        return
    with ui.status("Contacting TikTok…"), _open_client(args) as cl:
        if not cl.http.is_logged_in:
            raise exceptions.AuthError("Not logged in")
        if action == "list":
            resp = cl.direct_conversations(limit=args.limit)
        elif action == "create":
            resp = cl.direct_create_conversation(
                args.participants, conversation_type=2 if len(args.participants) > 2 else 1, name=args.name
            )
        else:
            chat, short_id = args.conversation_id, args.short_id
            if action == "info":
                resp = cl.direct_conversation_info(chat, conversation_short_id=short_id)
            elif action == "read":
                resp = cl.direct_messages(chat, conversation_short_id=short_id, limit=args.limit)
            elif action == "send":
                resp = cl.direct_send(chat, args.text, conversation_short_id=short_id)
            elif action == "share":
                resp = cl.direct_share(chat, args.post, conversation_short_id=short_id)
            elif action == "photo":
                if not Path(args.photo).expanduser().is_file():
                    raise CLIError(f"No such file: {args.photo}")
                resp = cl.direct_send_photo(chat, args.photo, conversation_short_id=short_id)
            elif action == "recall":
                resp = cl.direct_recall_message(
                    chat, conversation_short_id=short_id, server_message_id=args.msg_id
                )
            elif action == "react":
                resp = cl.direct_react(chat, conversation_short_id=short_id, server_message_id=args.msg_id,
                                       key=args.emoji, remove=args.remove)
            elif action == "mark-read":
                resp = cl.direct_mark_read(chat, conversation_short_id=short_id, read_message_index=args.index)
            else:
                resp = cl.direct_typing(chat, conversation_short_id=short_id, typing=not args.stop)

    if action == "list":
        page = resp.conversation_list
        chats = page.conversations if page else []
        _finish_dm(ui, resp, "", as_json=as_json, has_more=page.has_more if page else False,
                   next_cursor=page.next_cursor if page else 0, conversations=[asdict(c) for c in chats])
        if not as_json:
            show_conversations(ui, chats)
    elif action == "read":
        messages = resp.conversation_messages
        found = messages.messages if messages else []
        _finish_dm(ui, resp, "", as_json=as_json, log_id=resp.log_id,
                   has_more=messages.has_more if messages else False,
                   next_cursor=messages.next_cursor if messages else 0, messages=[_message_json(m) for m in found])
        if not as_json:
            show_messages(ui, [m for m in found if m.visible])
    elif action == "info":
        info = resp.conversation_info
        _finish_dm(ui, resp, "", as_json=as_json, conversation=_maybe_dict(info))
        if not as_json:
            show_conversations(ui, [info] if info else [])
    elif action == "create":
        created = resp.create_conversation.conversation if resp.create_conversation else None
        done = f"Conversation ready  {ui.dim(_chat_ids(created))}" if created else ""
        _finish_dm(ui, resp, done, as_json=as_json, result=_maybe_dict(resp.create_conversation))
        if not created and not as_json:
            raise CLIError("TikTok did not return a conversation.")
    elif action in ("send", "share", "photo"):
        sent = resp.send_result
        refused = resp.status_code == 0 and (sent is None or sent.refused)
        suffix = f"  {ui.dim(f'message {sent.server_message_id}')}" if sent and sent.server_message_id else ""
        _finish_dm(ui, resp, "" if refused else f"Sent{suffix}", as_json=as_json, log_id=resp.log_id,
                   send_result=_maybe_dict(sent))
        if refused:
            why = clean(sent.refusal) if sent else "it did not confirm the message."
            raise CLIError(f"TikTok did not deliver this message: {why}")
    elif action == "recall":
        _finish_dm(ui, resp, "Message unsent", as_json=as_json, recall_result=_maybe_dict(resp.recall_result))
    elif action == "react":
        done = f"Removed {args.emoji}" if args.remove else f"Reacted with {args.emoji}"
        _finish_dm(ui, resp, done, as_json=as_json, modify_property=_maybe_dict(resp.modify_property))
    elif action == "mark-read":
        _finish_dm(ui, resp, "Marked as read", as_json=as_json)
    else:
        _finish_dm(ui, resp, "Typing indicator cleared" if args.stop else "Typing indicator shown", as_json=as_json)


def cmd_limits(args: argparse.Namespace, ui: UI) -> None:
    path = Path(args.settings)
    if not path.exists():
        raise CLIError("You are not logged in.", "Log in with: tiktokrapi login")
    try:
        settings = ClientSettings.load(path)
    except ValueError as exc:
        raise CLIError(f"{path} is not a valid settings file.", "Create a new one with: tiktokrapi login") from exc
    pacer = ActionPacer(DEFAULT_LIMITS, settings.actions)
    if args.resume:
        pacer.resume()
        settings.actions = pacer.history
        settings.dump(path)
    until, hour, day = pacer.paused_until, pacer.count(HOUR), pacer.count(DAY)
    if args.as_json:
        _json({
            "last_hour": hour, "per_hour": DEFAULT_LIMITS.per_hour,
            "last_day": day, "per_day": DEFAULT_LIMITS.per_day,
            "gap_seconds": list(DEFAULT_LIMITS.gap),
            "paused_until": until.astimezone().isoformat() if until else None,
            "paused_because": pacer.paused_because or None,
        })
        return
    ui.heading("Action limits", "likes, follows, comments, posts, and messages")
    low, high = DEFAULT_LIMITS.gap
    ui.fields([
        ("Last hour", f"{hour} of {DEFAULT_LIMITS.per_hour}"),
        ("Last 24 hours", f"{day} of {DEFAULT_LIMITS.per_day}"),
        ("Between actions", f"{low:.0f} to {high:.0f} seconds"),
        ("Status", ui.bad(f"paused until {clock_time(until)}") if until else ui.good("ready")),
        *([("Reason", clean(pacer.paused_because))] if until else []),
    ])
    if until:
        print(ui.dim("\nEnd the pause early with: tiktokrapi limits --resume"))


def cmd_doctor(args: argparse.Namespace, ui: UI) -> None:
    node_bin = shutil.which("node")
    node_ver = ""
    if node_bin:
        proc = subprocess.run([node_bin, "--version"], capture_output=True, text=True, check=False)
        node_ver = proc.stdout.strip()

    signer_ok = False
    signer_err = ""
    try:
        s = Signer("Mozilla/5.0")
        signer_ok = s.ping()
        s.close()
    except Exception as exc:
        signer_err = str(exc)

    settings_path = Path(args.settings)
    settings_exists = settings_path.exists()
    settings_valid = False
    has_sessionid = False
    if settings_exists:
        try:
            loaded = ClientSettings.load(settings_path)
            settings_valid = True
            has_sessionid = bool(loaded.cookies.get("sessionid") or loaded.cookies.get("sid_tt"))
        except Exception:
            settings_valid = False

    session_live: bool | None = None
    if args.online and signer_ok and settings_valid and has_sessionid:
        with ui.status("Checking live TikTok session…"), _open_client(args) as cl:
            session_live = cl.is_session_valid()

    report = {
        "version": __version__,
        "python": platform.python_version(),
        "node": node_ver or None,
        "signer_ok": signer_ok,
        "signer_error": signer_err or None,
        "settings_file": str(settings_path),
        "settings_exists": settings_exists,
        "settings_valid": settings_valid,
        "has_sessionid": has_sessionid,
        "session_live": session_live,
    }
    if args.as_json:
        _json(report)
        return
    ui.heading("tiktokrapi doctor", f"v{__version__}")
    rows = [
        ("Python", platform.python_version()),
        ("Node.js", node_ver or ui.dim("not installed (optional)")),
        ("Signer", ui.good("ready (pure Python)") if signer_ok else ui.bad(signer_err or "failed")),
        ("Settings", f"{settings_path} ({'valid' if settings_valid else 'invalid'})" if settings_exists else ui.dim(f"{settings_path} (not found)")),
        ("Session", ui.good("sessionid present") if has_sessionid else ui.dim("anonymous")),
    ]
    if session_live is not None:
        rows.append(("Live check", ui.good("authenticated") if session_live else ui.bad("expired or rejected")))
    ui.fields(rows)


def cmd_transcript(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Loading transcript…"), _open_client(args) as cl:
        video = cl.video_info(args.target)
        if not (video.video and video.video.subtitles):
            raise CLIError("This post has no subtitles, so there is no transcript.")
        language, vtt = cl.video_subtitles(video.id, language=args.lang, video=video)
    if args.vtt:
        print(vtt)
    elif not ui.tty:
        print(parse_webvtt_transcript(vtt))
    else:
        ui.heading("Transcript", _handle(video.author), clean(language))
        ui.paragraph(clean(parse_webvtt_transcript(vtt)))


# --- login ----------------------------------------------------------------------------------


def _ask(prompt: str, *, secret: bool = False) -> str:
    try:
        return (getpass.getpass(prompt) if secret else input(prompt)).strip()
    except EOFError:
        raise CLIError("This login method needs you to type something, but there is no terminal.",
                       "See the options with: tiktokrapi login --help") from None


def _choose_login(ui: UI) -> str:
    print(ui.bold("Log in to TikTok"))
    print()
    for i, (_, label, about) in enumerate(LOGIN_METHODS, 1):
        print(f"  {ui.accent(str(i))}  {label:<12}{ui.dim(about)}")
    print()
    names = [name for name, _, _ in LOGIN_METHODS]
    while True:
        answer = _ask(f"Choose 1–{len(names)} [1]: ").lower()
        answer = LOGIN_ALIASES.get(answer, answer)
        if answer in names:
            return answer
        if answer in {str(i) for i in range(1, len(names) + 1)}:
            return names[int(answer) - 1]
        print(ui.warn(f"Type a number from 1 to {len(names)}, or press Enter for the QR code."))


def _finish_login(cl: Client, path: str, ui: UI, status: Status) -> None:
    status.update("Saving session…")
    saved = cl.dump_settings(path)
    try:
        name = clean((cl.account_info().get("data") or {}).get("username"))
    except (exceptions.TikTokError, CurlError):
        name = ""  # the login worked; only the name is missing
    who = f" as {ui.accent('@' + name)}" if name else ""
    status.print(f"{ui.good('✓')} Logged in{who}")
    status.print(ui.dim(f"  Session saved to {saved}. Keep this file private: it gives access to your account."))


def _login_qr(args: argparse.Namespace, ui: UI, path: str) -> None:
    qr_out, no_open = getattr(args, "qr_out", None), getattr(args, "no_open", False)
    messages = {
        "new": "Waiting for you to scan…",
        "scanned": "Scanned. Now tap Confirm on your phone…",
        "confirmed": "Confirmed. Finishing login…",
    }

    with ui.status("Getting a QR code…") as status, Client(proxy=args.proxy) as cl:
        def on_qr(qr: Any) -> None:
            modules = qr_modules(qr.qrcode_png) if ui.color else None
            size = shutil.get_terminal_size()
            drawn = (
                modules is not None
                and bool(modules)
                and len(modules) + 4 <= size.columns
                and (len(modules) + 5) // 2 + 3 <= size.lines
            )
            if drawn and modules is not None:
                status.print(f"{render_qr(modules)}\n\nScan this code with the TikTok app on your phone.")
            if qr_out or not drawn:
                image = qr.save_png(qr_out or DEFAULT_QR_FILE)
                status.print(f"QR code saved to {image}. Scan it with the TikTok app on your phone.")
                if not drawn and not no_open and platform.system() == "Darwin":
                    subprocess.run(["open", str(image)], check=False)
            status.update(messages["new"])

        def on_status(state: str) -> None:
            message = messages.get(state)
            if message and message != status.message:
                status.update(message)
                if not ui.status_line:
                    status.print(message)

        cl.login_qr(on_qr=on_qr, on_status=on_status, timeout=getattr(args, "timeout", 180.0))
        _finish_login(cl, path, ui, status)


def _login_password(args: argparse.Namespace, ui: UI, path: str) -> None:
    user = getattr(args, "username", None) or _ask("Email or username: ")
    password = _ask("Password: ", secret=True)
    if not user or not password:
        raise CLIError("Both a username and a password are needed.")
    print(ui.dim("Logging in…"), flush=True)  # no spinner: this step may ask for a code
    with Client(proxy=args.proxy) as cl:
        cl.login(user, password, method=getattr(args, "method", "auto"),
                 verification_code_handler=lambda _: _ask("Code from your email: "))
        with ui.status("Saving session…") as status:
            _finish_login(cl, path, ui, status)


def _login_email(args: argparse.Namespace, ui: UI, path: str) -> None:
    email = getattr(args, "email", None) or _ask("Email address: ")
    if not email:
        raise CLIError("An email address is needed.")
    print(ui.dim("Sending a code…"), flush=True)
    with Client(proxy=args.proxy) as cl:
        cl.login_email_code(email, code_handler=lambda to: _ask(f"6-digit code sent to {to}: "))
        with ui.status("Saving session…") as status:
            _finish_login(cl, path, ui, status)


def _login_session(args: argparse.Namespace, ui: UI, path: str) -> None:
    sessionid = getattr(args, "sessionid", None) or _ask("sessionid cookie (hidden as you type): ", secret=True)
    if not sessionid:
        raise CLIError("A sessionid is needed.", "Copy the sessionid cookie from tiktok.com in your browser.")
    with ui.status("Checking session…") as status, Client(proxy=args.proxy) as cl:
        cl.login_by_sessionid(sessionid)
        _finish_login(cl, path, ui, status)


def _login_cdp(args: argparse.Namespace, ui: UI, path: str) -> None:
    url = getattr(args, "cdp_url", "http://127.0.0.1:9222")
    with ui.status("Reading the session from your browser…") as status, \
            Client.from_cdp(url, save_settings=path, proxy=args.proxy) as cl:
        _finish_login(cl, path, ui, status)


LOGIN_HANDLERS = {"qr": _login_qr, "password": _login_password, "email": _login_email,
                  "session": _login_session, "cdp": _login_cdp}


def cmd_login(args: argparse.Namespace, ui: UI) -> None:
    method = args.login_method or _choose_login(ui)
    LOGIN_HANDLERS[method](args, ui, getattr(args, "save", None) or args.settings)


# --- parser and help ------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    """argparse with short errors that suggest a fix."""

    def error(self, message: str) -> NoReturn:
        hint = f"See: {self.prog} --help"
        wrong = re.match(r"argument (?!-)[^:]*: invalid choice: '([^']*)'", message)
        if wrong:
            subs = next(a for a in self._actions if isinstance(a, argparse._SubParsersAction))
            close = difflib.get_close_matches(wrong[1], subs.choices, n=1)
            message = f"There is no '{wrong[1]}' command."
            hint = f"Did you mean: {self.prog} {close[0]}" if close else hint
        elif message.startswith("the following arguments are required: "):
            message = f"Missing {message.partition(': ')[2]}."
        _print_error(message, hint, no_color="--no-color" in sys.argv)
        self.exit(2)


class _RootParser(_Parser):
    def format_help(self) -> str:
        ui = UI.detect()
        lines = ["TikTok from your terminal.", "", f"{ui.bold('Usage')}  tiktokrapi <command> [options]"]
        for group, commands in COMMANDS.items():
            lines += ["", ui.bold(group)]
            lines += [f"  {f'{name} {arguments}':<26}{ui.dim(about)}" for name, arguments, about in commands]
        lines += ["", ui.bold("Options for every command")]
        for flag, about in (
            ("--settings <file>", f"Session file to use (default: {DEFAULT_SETTINGS})"),
            ("--proxy <url>", "Send requests through a proxy"),
            ("--no-color", "Plain text output"),
            ("--debug", "Show full error details"),
            ("--version", "Show the version"),
        ):
            lines.append(f"  {flag:<26}{ui.dim(about)}")
        lines += ["", ui.bold("Examples"), *(f"  {e}" for e in EXAMPLES), "",
                  "<link> can be a full link, a vm.tiktok.com short link, or a post ID.",
                  "Run tiktokrapi <command> --help for the options of one command.", ""]
        return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    def add_shared(p: argparse.ArgumentParser, *, root: bool = False) -> None:
        # Accepted before or after the command; only the root parser sets the defaults.
        group = p.add_argument_group("options for every command")
        hide = argparse.SUPPRESS
        group.add_argument("--settings", metavar="file", default=DEFAULT_SETTINGS if root else hide,
                           help=f"session file to use (default: {DEFAULT_SETTINGS})")
        group.add_argument("--proxy", metavar="url", default=None if root else hide,
                           help="send requests through a proxy")
        group.add_argument("--no-color", action="store_true", default=False if root else hide,
                           help="plain text output")
        group.add_argument("--debug", action="store_true", default=False if root else hide,
                           help="show full error details")

    parser = _RootParser(prog="tiktokrapi")
    add_shared(parser, root=True)
    parser.add_argument("--version", action="version", version=f"tiktokrapi {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="command", parser_class=_Parser)

    def command(name: str, run: Callable[[argparse.Namespace, UI], None], *, link: str = "",
                json_out: bool = False, out: bool = False) -> argparse.ArgumentParser:
        p = sub.add_parser(name, description=f"{SUMMARIES[name]}.")
        p.set_defaults(run=run)
        if link:
            p.add_argument("target", metavar="link", help=link)
        if json_out:
            p.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
        if out:
            p.add_argument("--out", metavar="folder", default=".", help="where to save (default: this folder)")
        add_shared(p)
        return p

    any_post = "post link, vm.tiktok.com short link, or post ID"

    p = command("app", cmd_app)
    p.add_argument("--port", type=int, metavar="n", help=f"address to use (default: {DEFAULT_APP_PORT}, or any free one)")
    p.add_argument("--no-open", action="store_true", help="don't open the browser")

    p = command("user", cmd_user, json_out=True)
    p.add_argument("username", metavar="name", help="TikTok username, with or without @")
    p.add_argument("--posts", type=int, metavar="n", default=0, help="also show the n newest posts")

    command("video", cmd_video, link=any_post, json_out=True)

    p = command("comments", cmd_comments, link=any_post, json_out=True)
    p.add_argument("--count", type=int, metavar="n", default=20, help="how many comments to load (default: 20)")
    p.add_argument("--replies", action="store_true", help="include the first replies to each comment")

    p = command("search", cmd_search, json_out=True)
    p.add_argument("keyword", metavar="words", help="what to search for; quote more than one word")
    p.add_argument("--users", action="store_true", help="search accounts instead of videos")
    p.add_argument("--live", action="store_true", help="search currently broadcasting LIVE streams")
    p.add_argument("--suggest", action="store_true", help="show autocomplete search suggestions")
    p.add_argument("--count", type=int, metavar="n", default=10, help="how many results to load (default: 10)")

    p = command("hashtag", cmd_hashtag, json_out=True)
    p.add_argument("tag", help="hashtag, with or without #")
    p.add_argument("--count", type=int, metavar="n", default=10, help="how many videos to load (default: 10)")

    p = command("effect", cmd_effect, json_out=True, link="effect link or ID, shown by: tiktokrapi video <link>")
    p.add_argument("--count", type=int, metavar="n", default=10, help="how many videos to load (default: 10)")

    p = command("fyp", cmd_fyp, json_out=True)
    p.add_argument("--count", type=int, metavar="n", default=10, help="how many videos to load (default: 10)")

    p = command("explore", cmd_explore, json_out=True)
    p.add_argument("--category", default=ALL_CATEGORIES, help="category ID or name (default: 120 = All)")
    p.add_argument("--categories", action="store_true", help="list available Explore categories")
    p.add_argument("--count", type=int, metavar="n", default=10, help="how many videos to load (default: 10)")

    p = command("live", cmd_live, json_out=True)
    p.add_argument("target", nargs="?", default=None, help="@username or numeric room ID")
    p.add_argument("--watch", metavar="target", default=None, help="stream real-time LIVE chat/gifts/likes/viewers (@user or room ID)")
    p.add_argument("--seconds", type=float, metavar="s", default=0.0, help="stop --watch after this many seconds")
    p.add_argument("--search", metavar="words", default=None, help="search active LIVE streams")
    p.add_argument("--check", metavar="room_ids", default=None, help="comma-separated room IDs to check alive status")
    p.add_argument("--batch", metavar="room_ids", default=None, help="comma-separated room IDs to fetch in batch")
    p.add_argument("--gifts", metavar="room_id", default=None, help="list LIVE gifts for a room ID")
    p.add_argument("--count", type=int, metavar="n", default=None,
                   help="how many results to load (default: 10), or events to --watch (default: no limit)")

    p = command("playlist", cmd_playlist, json_out=True)
    p.add_argument("target", help="@username (list playlists) or numeric playlist ID (list videos)")
    p.add_argument("--count", type=int, metavar="n", default=10, help="how many items to load (default: 10)")

    p = command("related", cmd_related, link=any_post, json_out=True)
    p.add_argument("--count", type=int, metavar="n", default=10, help="how many related videos to load")

    for name, fn, noun in (
        ("followers", cmd_followers, "followers"),
        ("following", cmd_following, "accounts"),
        ("liked", cmd_liked, "videos"),
        ("reposts", cmd_reposts, "videos"),
    ):
        p = command(name, fn, json_out=True)
        p.add_argument("username", metavar="name", help="TikTok username, with or without @ (or video link with --reposters)")
        p.add_argument("--count", type=int, metavar="n", default=20, help=f"how many {noun} to load (default: 20)")
        if name == "reposts":
            p.add_argument("--reposters", action="store_true", help="list users who reposted the given video ID/URL")

    p = command("saved", cmd_saved, json_out=True)
    p.add_argument("--count", type=int, metavar="n", default=20, help="how many saved videos to load")

    p = command("analytics", cmd_analytics, json_out=True)
    p.add_argument("target", metavar="link", nargs="?", default=None,
                   help="one of your posts (leave out for your whole account)")
    p.add_argument("--days", type=int, choices=(7, 28, 60, 365), default=7,
                   help="period for the whole account (default: 7)")

    p = command("collections", cmd_collections, json_out=True)
    p.add_argument("target", nargs="?", default=None,
                   help="@username, or a collection ID to list its videos (leave out for your own)")
    p.add_argument("--count", type=int, metavar="n", default=20, help="how many items to load (default: 20)")

    for name, fn in (("follow-requests", cmd_follow_requests), ("blocked", cmd_blocked)):
        p = command(name, fn, json_out=True)
        p.add_argument("--count", type=int, metavar="n", default=20, help="how many accounts to load (default: 20)")
        if name == "follow-requests":
            answer = p.add_mutually_exclusive_group()
            answer.add_argument("--accept", metavar="name", default=None, help="let this person follow you")
            answer.add_argument("--decline", metavar="name", default=None, help="turn this person down")

    p = command("following-feed", cmd_following_feed, json_out=True)
    p.add_argument("--count", type=int, metavar="n", default=12, help="how many videos to load")

    p = command("download", cmd_download, out=True)
    p.add_argument("target", metavar="link", nargs="?", default=None, help=any_post)
    p.add_argument("--user", metavar="name", default=None, help="batch download posts from @username")
    p.add_argument("--hashtag", metavar="tag", default=None, help="batch download videos for #hashtag")
    p.add_argument("--playlist", metavar="id", default=None, help="batch download videos in playlist ID")
    p.add_argument("--from-file", metavar="file", default=None, help="batch download links listed in a file")
    p.add_argument("--count", type=int, metavar="n", default=10, help="max items in batch mode (default: 10)")
    p.add_argument("--archive", metavar="file", default=None, help="track downloaded video IDs and skip duplicates")
    p.add_argument("--skip-existing", action="store_true", help="skip files that already exist on disk")

    p = command("photo", cmd_photo, link=any_post, out=True)
    p.add_argument("--audio", action="store_true", help="also save the sound as MP3")

    p = command("music", cmd_music, json_out=True, out=True)
    p.add_argument("music_id", metavar="id", help="sound ID, shown by: tiktokrapi video <link>")
    p.add_argument("--videos", action="store_true", help="list videos using this sound instead of downloading MP3")
    p.add_argument("--count", type=int, metavar="n", default=10, help="how many videos when using --videos")

    p = command("transcript", cmd_transcript, link=any_post)
    p.add_argument("--lang", metavar="code", default=None, help="preferred language, such as eng")
    p.add_argument("--vtt", action="store_true", help="keep the timestamps (WebVTT format)")

    p = command("upload", cmd_upload, json_out=True)
    p.add_argument("files", metavar="file", nargs="+", help="a video, or 1 to 35 photos (PNG, JPEG, or WebP)")
    p.add_argument("--caption", default="", help="post caption (max 2200 chars)")
    p.add_argument("--visibility", choices=("public", "friends", "private"), default="public",
                   help="who can see the video (default: public)")
    p.add_argument("--schedule", type=int, metavar="seconds", default=0,
                   help="delay in seconds to schedule (900-864000)")
    p.add_argument("--auto-tags", action="store_true", help="auto-extract #hashtags and @mentions from caption")
    p.add_argument("--no-comment", action="store_true", help="disable comments")
    p.add_argument("--no-duet", action="store_true", help="disable duets")
    p.add_argument("--no-stitch", action="store_true", help="disable stitch")
    p.add_argument("--poster-delay", type=int, metavar="ms", default=0, help="cover frame offset in ms")
    p.add_argument("--title", default="", help="photo posts: headline above the caption")
    p.add_argument("--sound", metavar="id", default=None, help="photo posts: sound to play")
    p.add_argument("--cover", type=int, metavar="n", default=1, help="photo posts: which photo is the cover (default: 1)")

    p = command("block", cmd_block, json_out=True)
    p.add_argument("username", metavar="name", help="TikTok username, with or without @")
    p.add_argument("--undo", action="store_true", help="unblock instead")

    p = command("privacy", cmd_privacy, json_out=True)
    p.add_argument("level", choices=("private", "public"), help="private: only people you accept can follow and watch")

    command("delete", cmd_delete, link=any_post, json_out=True)

    p = command("visibility", cmd_visibility, link=any_post, json_out=True)
    p.add_argument("level", choices=("public", "friends", "private"), help="new visibility level")

    p = command("like", cmd_like, link=any_post, json_out=True)
    p.add_argument("--undo", action="store_true", help="unlike instead of like")

    p = command("favorite", cmd_favorite, link=any_post, json_out=True)
    p.add_argument("--undo", action="store_true", help="remove from favorites instead of adding")

    p = command("follow", cmd_follow, json_out=True)
    p.add_argument("username", metavar="name", help="TikTok username, with or without @")
    p.add_argument("--undo", action="store_true", help="unfollow instead of follow")

    p = command("comment", cmd_comment, link=any_post, json_out=True)
    p.add_argument("text", help="comment text to post")
    p.add_argument("--reply-to", metavar="cid", default=None, help="reply to an existing comment ID")

    dm = command("dm", cmd_dm, json_out=True)
    dm_sub = dm.add_subparsers(dest="dm_action", metavar="action", parser_class=_Parser)

    dm_list = dm_sub.add_parser("list", description="List your conversations.")
    dm_list.add_argument("--limit", type=int, default=20, help="how many threads to load")
    dm_list.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
    add_shared(dm_list)

    dm_info = dm_sub.add_parser("info", description="Show one conversation.")
    dm_info.add_argument("conversation_id", help="conversation ID, shown by: tiktokrapi dm list")
    dm_info.add_argument("--short-id", type=int, required=True, help="its short ID, shown by: tiktokrapi dm list")
    dm_info.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
    add_shared(dm_info)

    dm_create = dm_sub.add_parser("create", description="Create a 1:1 or group conversation.")
    dm_create.add_argument("participants", nargs="+", type=int, help="numeric user IDs")
    dm_create.add_argument("--name", default="", help="optional group name")
    dm_create.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
    add_shared(dm_create)

    dm_send = dm_sub.add_parser("send", description="Send a direct message.")
    dm_send.add_argument("conversation_id", help="conversation ID, shown by: tiktokrapi dm list")
    dm_send.add_argument("text", help="message text")
    dm_send.add_argument("--short-id", type=int, required=True, help="its short ID, shown by: tiktokrapi dm list")
    dm_send.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
    add_shared(dm_send)

    dm_share = dm_sub.add_parser("share", description="Send a TikTok post as a direct message.")
    dm_share.add_argument("conversation_id", help="conversation ID, shown by: tiktokrapi dm list")
    dm_share.add_argument("post", help="link or ID of the post")
    dm_share.add_argument("--short-id", type=int, required=True, help="its short ID, shown by: tiktokrapi dm list")
    dm_share.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
    add_shared(dm_share)

    dm_photo = dm_sub.add_parser("photo", description="Send a picture as a direct message.")
    dm_photo.add_argument("conversation_id", help="conversation ID, shown by: tiktokrapi dm list")
    dm_photo.add_argument("photo", help="PNG, JPEG, or WebP file")
    dm_photo.add_argument("--short-id", type=int, required=True, help="its short ID, shown by: tiktokrapi dm list")
    dm_photo.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
    add_shared(dm_photo)

    dm_watch = dm_sub.add_parser("watch", description="Show new messages as they arrive.")
    dm_watch.add_argument("--count", type=int, default=0, help="stop after this many events (default: keep going)")
    dm_watch.add_argument("--seconds", type=float, default=0.0, help="stop after this long (default: keep going)")
    dm_watch.add_argument("--own", action="store_true", help="also show what you send yourself")
    dm_watch.add_argument("--json", action="store_true", dest="as_json", help="print one JSON object per line")
    add_shared(dm_watch)

    dm_read = dm_sub.add_parser("read", description="Read the messages in a conversation.")
    dm_read.add_argument("conversation_id", help="conversation ID, shown by: tiktokrapi dm list")
    dm_read.add_argument("--short-id", type=int, required=True, help="its short ID, shown by: tiktokrapi dm list")
    dm_read.add_argument("--limit", type=int, default=20, help="how many messages to load")
    dm_read.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
    add_shared(dm_read)

    dm_recall = dm_sub.add_parser("recall", description="Unsend a message.")
    dm_recall.add_argument("conversation_id", help="conversation ID, shown by: tiktokrapi dm list")
    dm_recall.add_argument("--short-id", type=int, required=True, help="its short ID, shown by: tiktokrapi dm list")
    dm_recall.add_argument("--msg-id", type=int, required=True, help="message ID, shown by: tiktokrapi dm read")
    dm_recall.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
    add_shared(dm_recall)

    dm_react = dm_sub.add_parser("react", description="Add or remove a DM reaction.")
    dm_react.add_argument("conversation_id", help="conversation ID, shown by: tiktokrapi dm list")
    dm_react.add_argument("emoji", help="the emoji to react with")
    dm_react.add_argument("--short-id", type=int, required=True, help="its short ID, shown by: tiktokrapi dm list")
    dm_react.add_argument("--msg-id", type=int, required=True, help="message ID, shown by: tiktokrapi dm read")
    dm_react.add_argument("--remove", action="store_true", help="remove instead of add")
    dm_react.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
    add_shared(dm_react)

    dm_mark = dm_sub.add_parser("mark-read", description="Mark a conversation as read.")
    dm_mark.add_argument("conversation_id", help="conversation ID, shown by: tiktokrapi dm list")
    dm_mark.add_argument("--short-id", type=int, required=True, help="its short ID, shown by: tiktokrapi dm list")
    dm_mark.add_argument("--index", type=int, default=0, help="position of the last message to mark")
    dm_mark.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
    add_shared(dm_mark)

    dm_typing = dm_sub.add_parser("typing", description="Show or clear the typing indicator.")
    dm_typing.add_argument("conversation_id", help="conversation ID, shown by: tiktokrapi dm list")
    dm_typing.add_argument("--short-id", type=int, required=True, help="its short ID, shown by: tiktokrapi dm list")
    dm_typing.add_argument("--stop", action="store_true", help="clear the indicator instead of showing it")
    dm_typing.add_argument("--json", action="store_true", dest="as_json", help="print the raw data as JSON")
    add_shared(dm_typing)

    command("me", cmd_me, json_out=True)
    p = command("inbox", cmd_inbox, json_out=True)
    p.add_argument("--limit", type=int, metavar="n", default=20, help="how many messages to load (default: 20)")
    p = command("notifications", cmd_notifications, json_out=True)
    p.add_argument("--counts", action="store_true", help="show unread counts without marking anything as read")
    p = command("limits", cmd_limits, json_out=True)
    p.add_argument("--resume", action="store_true", help="end a pause early")
    p = command("doctor", cmd_doctor, json_out=True)
    p.add_argument("--online", action="store_true", help="also verify the saved session live against TikTok")

    def add_save(p: argparse.ArgumentParser) -> None:
        p.add_argument("--save", metavar="file", default=argparse.SUPPRESS,
                       help="where to save the session (default: the --settings file)")

    def add_qr_options(p: argparse.ArgumentParser) -> None:
        p.add_argument("--qr-out", metavar="file", default=None, help="also save the QR code as a PNG")
        p.add_argument("--no-open", action="store_true",
                       help="do not open the PNG when the code cannot be drawn in the terminal")
        p.add_argument("--timeout", type=float, metavar="seconds", default=180.0,
                       help="how long to wait for the scan (default: 180)")

    login = command("login", cmd_login)
    add_save(login)
    methods = login.add_subparsers(dest="login_method", metavar="method", title="methods",
                                   parser_class=_Parser)
    login_parsers = {name: methods.add_parser(name, help=f"{label}: {about}", description=f"{label}: {about}.")
                     for name, label, about in LOGIN_METHODS}
    for p in login_parsers.values():
        add_save(p)
        add_shared(p)
    add_qr_options(login_parsers["qr"])
    login_parsers["password"].add_argument("username", nargs="?", help="asked for if left out")
    login_parsers["password"].add_argument("--method", choices=("auto", "http", "browser"), default="auto",
                                           help="auto tries HTTP first, then a browser window")
    login_parsers["email"].add_argument("email", nargs="?", help="asked for if left out")
    login_parsers["session"].add_argument("sessionid", nargs="?", help="asked for, hidden, if left out")
    login_parsers["cdp"].add_argument("--cdp-url", metavar="url", default="http://127.0.0.1:9222",
                                      help="browser debugging address (default: http://127.0.0.1:9222)")

    alias = sub.add_parser("login-qr", description="Same as: tiktokrapi login qr")
    alias.set_defaults(run=cmd_login, login_method="qr")
    add_save(alias)
    add_qr_options(alias)
    add_shared(alias)
    return parser


# --- errors and entry point -----------------------------------------------------------------


def _print_error(message: str, hint: str = "", *, no_color: bool = False) -> None:
    ui = UI(color=sys.stderr.isatty() and not no_color and not os.environ.get("NO_COLOR"))
    print(f"{ui.bad('error:')} {message}", file=sys.stderr)
    if hint:
        print(ui.dim(hint), file=sys.stderr)


def _explain(exc: Exception, args: argparse.Namespace) -> tuple[str, str]:
    """Turn an exception into what happened and what to do next."""
    text = clean(str(exc))
    logging_in = args.run is cmd_login
    if isinstance(exc, CLIError):
        return text, exc.hint
    if isinstance(exc, exceptions.PrivateAccount):
        return "This account or post is private.", "Log in with an approved account to view it."
    if isinstance(exc, exceptions.ActionPaused):
        return f"{text}.", "Nothing was sent." + (
            " End the pause early with: tiktokrapi limits --resume" if exc.reason else "")
    if isinstance(exc, exceptions.ActionBlocked):
        if not exc.status_code:  # TikTok said OK and then dropped it, which the exception explains
            what, _, next_step = text.partition(". ")
            return f"{what.rstrip('.')}.", next_step
        detail = clean(exc.status_msg)
        return (f"TikTok rejected this action{f': {detail}' if detail else ''} (code {exc.status_code}).",
                "It may be limiting your account. Wait a while before you try again.")
    if isinstance(exc, exceptions.NotLive):
        return f"{text[:1].upper()}{text[1:]}.", ""
    if isinstance(exc, exceptions.LiveDisconnected):
        return ("Lost the connection to the LIVE and could not get it back.",
                "Check your internet connection, then run the command again.")
    if isinstance(exc, (CurlError, exceptions.NetworkError)):
        return "Could not reach TikTok.", "Check your internet connection" + (" and the --proxy address." if args.proxy else ".")
    if isinstance(exc, (exceptions.SignatureError, exceptions.RateLimited)):
        return ("TikTok did not answer this request, usually because it is limiting your connection.",
                "Wait a few minutes and try again, or use another connection with --proxy.")
    if isinstance(exc, exceptions.LoginRateLimited):
        return "TikTok is blocking password logins for now.", "Log in without a password: tiktokrapi login qr"
    if isinstance(exc, exceptions.LoginError) and "QR login" in text:
        reason = {"expired": "The QR code expired.", "refuse": "The login was declined on your phone."}
        return reason.get(exc.code, "Nobody scanned the QR code in time."), "Get a new code: tiktokrapi login qr"
    if isinstance(exc, exceptions.LoginRequired):
        return "TikTok only shows this to logged-in users from your connection.", "Log in with: tiktokrapi login"
    if isinstance(exc, exceptions.AuthError) and not logging_in:
        if text.startswith("Not logged in"):
            return "You are not logged in.", "Log in with: tiktokrapi login"
        if Path(args.settings).exists():
            return "TikTok refused this request.", "Your session may have expired. Log in again: tiktokrapi login"
        return ("TikTok refused this request.",
                "It may need an account (tiktokrapi login), or TikTok may be limiting your connection.")
    if isinstance(exc, exceptions.SignerError) and "did not start" in text:
        return ("The request signer could not start.",
                "The optional NodeSigner needs Node.js 20.19 or newer and the JS bundles; the default Python signer needs neither.")
    if isinstance(exc, ValueError) and "video ID" in text:
        return f"{getattr(args, 'target', 'That')!r} is not a TikTok link or post ID.", ""
    return text or type(exc).__name__, ""


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    started = time.time()
    try:
        if args.command:
            args.ui = UI.detect(no_color=args.no_color)
            args.run(args, args.ui)
        else:
            parser.print_help()
        sys.stdout.flush()
        return 0
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.", file=sys.stderr)
        return 130
    except BrokenPipeError:  # the reader closed early, as in `tiktokrapi search cats | head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except (CLIError, exceptions.TikTokError, CurlError, OSError, ValueError) as exc:
        if args.debug:
            raise
        what, hint = _explain(exc, args)
        pacer: ActionPacer | None = getattr(args, "pacer", None)
        if pacer is not None and pacer.paused_until and pacer.history.pause_changed >= started:
            hint = f"{hint} Actions are now paused until {clock_time(pacer.paused_until)}.".strip()
        _print_error(what, hint, no_color=args.no_color)
        return 1


if __name__ == "__main__":
    sys.exit(main())
