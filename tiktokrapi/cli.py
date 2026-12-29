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
from collections.abc import Callable, Iterable
from dataclasses import asdict
from pathlib import Path
from typing import Any, NoReturn

from curl_cffi import CurlError

from . import Client, __version__, exceptions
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
from .im_proto import DirectMessage
from .mixins.feed import parse_webvtt_transcript
from .types import Comment, User, Video

DEFAULT_SETTINGS = "settings.json"
DEFAULT_QR_FILE = "tiktok_login_qr.png"

# (command, arguments, summary) — drives both the overview and each command's own help.
COMMANDS: dict[str, list[tuple[str, str, str]]] = {
    "Browse": [
        ("user", "<name>", "Show a profile (add --posts 5 for recent posts)"),
        ("video", "<link>", "Show the details of a post"),
        ("comments", "<link>", "Read comments (add --replies for threads)"),
        ("search", "<words>", "Find videos (add --users for accounts)"),
        ("hashtag", "<tag>", "List videos for a hashtag"),
        ("fyp", "", "Show the For You feed"),
    ],
    "Save": [
        ("download", "<link>", "Save a video as MP4"),
        ("photo", "<link>", "Save the photos from a carousel post"),
        ("music", "<id>", "Save a sound as MP3"),
        ("transcript", "<link>", "Print what is said in a video"),
    ],
    "Your account": [
        ("login", "[method]", "Log in and save the session"),
        ("me", "", "Show your profile"),
        ("inbox", "", "Read recent direct messages"),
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


def _message_text(m: DirectMessage) -> str:
    """Readable text, or "" for shared posts, stickers, and other structured messages."""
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


def show_saved(ui: UI, name: str, facts: str, details: list[str], caption: str = "") -> None:
    print(f"{ui.good('✓')} Saved {ui.bold(name)}  {ui.dim(facts)}")
    if any(details):
        print(f"  {ui.dots(*details)}")
    if caption:
        print(f"  {ui.dim(truncate(caption, ui.reading_width - 2))}")


# --- commands -------------------------------------------------------------------------------


def _open_client(args: argparse.Namespace) -> Client:
    path = Path(args.settings)
    if not path.exists():
        if args.settings != DEFAULT_SETTINGS:
            raise CLIError(f"There is no settings file at {path}.", f"Create it with: tiktokrapi login --save {path}")
        return Client(proxy=args.proxy, delay_range=(0.4, 0.9))
    try:
        return Client.from_settings(path, proxy=args.proxy, delay_range=(0.4, 0.9))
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
    messages = messages[: args.limit] if args.limit > 0 else messages
    if args.as_json:
        _json({"status_code": resp.status_code, "error_desc": resp.error_desc, "inboxes": len(resp.inboxes),
               "messages": [{**asdict(m), "text": m.text} for m in messages]})
        return
    ui.heading("Inbox", plural(len(messages), "message"))
    if messages:
        show_inbox(ui, messages, own_id)
    else:
        ui.empty("No messages yet.")


def cmd_download(args: argparse.Namespace, ui: UI) -> None:
    with ui.status("Finding video…") as status, _open_client(args) as cl:
        video = cl.video_info(args.target)
        if video.is_photo:
            raise CLIError("That post is a photo carousel, not a video.", f"Save it with: tiktokrapi photo {video.id}")
        status.update(f"Downloading from {_handle(video.author)}…")
        path = cl.video_download(video.id, folder=args.out, video=video)
    if not ui.tty:
        print(path)
        return
    show_saved(ui, str(path), file_size(path.stat().st_size),
               [ui.accent(_handle(video.author)), *map(ui.dim, _media_facts(video))], _caption(video))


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
    with ui.status("Finding sound…") as status, _open_client(args) as cl:
        sound = cl.music_info(args.music_id)
        status.update("Downloading sound…")
        path = cl.music_download(sound.id, folder=args.out, music=sound)
    if not ui.tty:
        print(path)
        return
    show_saved(ui, str(path), file_size(path.stat().st_size),
               [clean(sound.title), ui.dim(clean(sound.author_name)), ui.dim(duration(sound.duration))])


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
            drawn = bool(modules) and len(modules) + 4 <= size.columns and (len(modules) + 5) // 2 + 3 <= size.lines
            if drawn:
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
            lines += [f"  {f'{name} {arguments}':<21}{ui.dim(about)}" for name, arguments, about in commands]
        lines += ["", ui.bold("Options for every command")]
        for flag, about in (
            ("--settings <file>", f"Session file to use (default: {DEFAULT_SETTINGS})"),
            ("--proxy <url>", "Send requests through a proxy"),
            ("--no-color", "Plain text output"),
            ("--debug", "Show full error details"),
            ("--version", "Show the version"),
        ):
            lines.append(f"  {flag:<21}{ui.dim(about)}")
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
    p.add_argument("--count", type=int, metavar="n", default=10, help="how many results to load (default: 10)")

    p = command("hashtag", cmd_hashtag, json_out=True)
    p.add_argument("tag", help="hashtag, with or without #")
    p.add_argument("--count", type=int, metavar="n", default=10, help="how many videos to load (default: 10)")

    p = command("fyp", cmd_fyp, json_out=True)
    p.add_argument("--count", type=int, metavar="n", default=10, help="how many videos to load (default: 10)")

    command("download", cmd_download, link=any_post, out=True)
    p = command("photo", cmd_photo, link=any_post, out=True)
    p.add_argument("--audio", action="store_true", help="also save the sound as MP3")
    p = command("music", cmd_music, out=True)
    p.add_argument("music_id", metavar="id", help="sound ID, shown by: tiktokrapi video <link>")
    p = command("transcript", cmd_transcript, link=any_post)
    p.add_argument("--lang", metavar="code", default=None, help="preferred language, such as eng")
    p.add_argument("--vtt", action="store_true", help="keep the timestamps (WebVTT format)")

    command("me", cmd_me, json_out=True)
    p = command("inbox", cmd_inbox, json_out=True)
    p.add_argument("--limit", type=int, metavar="n", default=20, help="how many messages to load (default: 20)")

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
    if isinstance(exc, CurlError):
        return "Could not reach TikTok.", "Check your internet connection" + (" and the --proxy address." if args.proxy else ".")
    if isinstance(exc, (exceptions.SignatureError, exceptions.RateLimited)):
        return ("TikTok did not answer this request, usually because it is limiting your connection.",
                "Wait a few minutes and try again, or use another connection with --proxy.")
    if isinstance(exc, exceptions.LoginRateLimited):
        return "TikTok is blocking password logins for now.", "Log in without a password: tiktokrapi login qr"
    if isinstance(exc, exceptions.LoginError) and "QR login" in text:
        reason = {"expired": "The QR code expired.", "refuse": "The login was declined on your phone."}
        return reason.get(exc.code, "Nobody scanned the QR code in time."), "Get a new code: tiktokrapi login qr"
    if isinstance(exc, exceptions.AuthError) and not logging_in:
        if text.startswith("Not logged in"):
            return "You are not logged in.", "Log in with: tiktokrapi login"
        if Path(args.settings).exists():
            return "TikTok refused this request.", "Your session may have expired. Log in again: tiktokrapi login"
        return ("TikTok refused this request.",
                "It may need an account (tiktokrapi login), or TikTok may be limiting your connection.")
    if isinstance(exc, exceptions.SignerError) and "did not start" in text:
        return ("The request signer could not start.",
                "It needs Node.js 20.19 or newer and the signer files described in the README.")
    if isinstance(exc, ValueError) and "video ID" in text:
        return f"{getattr(args, 'target', 'That')!r} is not a TikTok link or post ID.", ""
    return text or type(exc).__name__, ""


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command:
            args.run(args, UI.detect(no_color=args.no_color))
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
        _print_error(*_explain(exc, args), no_color=args.no_color)
        return 1


if __name__ == "__main__":
    sys.exit(main())
