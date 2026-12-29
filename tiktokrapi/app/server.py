"""A small web server for this computer only. It reads public data and never uses your login."""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import queue
import re
import threading
import time
from collections.abc import Callable, Generator
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from curl_cffi import CurlError

from .. import Client, exceptions
from ..webcast_proto import LiveEvent
from .report import build_report, latest_posts, zone

POSTS = 60
KEEP_FOR = 600  # seconds a profile is reused before it is read again
MAX_KEPT = 50
MAX_STREAMS = 4
FLUSH_EVERY = 0.25
PING_EVERY = 10.0
SETTLING = 5.0  # how long after joining TikTok still sends older messages
CLOCK_SLACK = 3.0

STATIC = Path(__file__).with_name("static")  # built from `web/` with `npm run build`
HEADERS = {
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store, no-transform",
}
PICTURES = "https://*.tiktokcdn.com https://*.tiktokcdn-us.com https://*.tiktokcdn-eu.com"


def page_policy(html: str) -> str:
    """What a page may load: its own files, TikTok's pictures, and only the scripts written in it."""
    inline = re.findall(r"<script(?![^>]*\ssrc=)[^>]*>(.*?)</script>", html, re.DOTALL)
    hashes = {f"'sha256-{base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()}'" for s in inline}
    return (
        f"default-src 'none'; script-src 'self' {' '.join(sorted(hashes))}; style-src 'self' 'unsafe-inline'; "
        f"font-src 'self'; connect-src 'self'; img-src 'self' data: blob: {PICTURES}; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )


def static_files(root: Path = STATIC) -> dict[str, Path]:
    """Every address the page can load, so a request can never reach any other file."""
    found: dict[str, Path] = {}
    for file in root.rglob("*") if root.is_dir() else ():
        if file.is_file():
            path = "/" + file.relative_to(root).as_posix()
            found[path] = file
            if file.suffix == ".html":
                found[path.removesuffix(".html").removesuffix("index") or "/"] = file
    return found


class Problem(Exception):
    """Something to tell the person using the app."""

    def __init__(self, title: str, hint: str = "", status: int = HTTPStatus.BAD_GATEWAY) -> None:
        super().__init__(title)
        self.title, self.hint, self.status = title, hint, status

    def as_dict(self) -> dict[str, str]:
        return {"title": self.title, "hint": self.hint}


def username(text: str) -> str:
    """The username in `name`, `@name` or a profile link."""
    text = text.strip()
    link = re.search(r"tiktok\.com/@([\w.]+)", text)
    name = link.group(1) if link else text.lstrip("@")
    if not re.fullmatch(r"[\w.]{1,40}", name):
        raise Problem("That doesn't look like a TikTok username.",
                      "Type a name like duolingo, or paste a profile link.", HTTPStatus.BAD_REQUEST)
    return name.lower()


def explain(exc: Exception, name: str) -> Problem:
    if isinstance(exc, Problem):
        return exc
    if isinstance(exc, exceptions.NotLive):
        return Problem(f"@{name} isn't LIVE right now.", "Try again when they go LIVE.", HTTPStatus.NOT_FOUND)
    if isinstance(exc, exceptions.NotFound):
        return Problem(f"There's no TikTok account called @{name}.", "Check the spelling.", HTTPStatus.NOT_FOUND)
    if isinstance(exc, exceptions.PrivateAccount):
        return Problem(f"@{name} is a private account.", "Only public accounts can be shown here.", HTTPStatus.FORBIDDEN)
    if isinstance(exc, exceptions.LiveDisconnected):
        return Problem("The connection to this LIVE was lost.", "Check your internet connection, then join again.")
    if isinstance(exc, (CurlError, exceptions.NetworkError)):
        return Problem("Couldn't reach TikTok.", "Check your internet connection, then try again.")
    if isinstance(exc, exceptions.TikTokError):
        return Problem("TikTok didn't answer this request.",
                       "It's probably limiting your connection. Wait a few minutes, then try again.")
    raise exc


def live_event(ev: LiveEvent) -> dict[str, Any] | None:
    """One LIVE event as the page wants it, or None for events it doesn't show."""
    out: dict[str, Any] = {"kind": ev.kind, "name": ev.user.nickname or ev.user.username, "username": ev.user.username}
    if ev.chat is not None:
        return {**out, "text": ev.chat.content}
    if ev.gift is not None:
        if not ev.gift.is_final:  # the same gift is reported again when its combo ends
            return None
        return {**out, "gift": ev.gift.name or "a gift", "count": max(1, ev.gift.repeat_count),
                "diamonds": ev.gift.total_diamonds}
    if ev.like is not None:
        return {**out, "count": ev.like.count, "total": ev.like.total}
    if ev.room_user_seq is not None:
        return {"kind": "viewers", "count": ev.room_user_seq.viewer_count}
    if ev.kind in ("join", "follow", "share"):
        return out
    if ev.kind in ("pause", "resume", "end"):
        return {"kind": ev.kind}
    return None


def sent_before(ev: LiveEvent, moment: float) -> bool:
    """Whether TikTok says this happened before `moment`. Joining a LIVE also sends its recent chat."""
    source = ev.chat or ev.gift or ev.like or ev.member or ev.social
    sent = source.common.create_time / 1000 if source is not None else 0
    return 0 < sent < moment


class AppServer(ThreadingHTTPServer):
    """`AppServer(port=0).serve_forever()` runs the app on this computer; `url` is its address."""

    daemon_threads = True

    def __init__(self, port: int = 0, *, new_client: Callable[[], Client] | None = None, proxy: str | None = None) -> None:
        super().__init__(("127.0.0.1", port), _Handler)
        self.port: int = self.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/"
        # Always without a login, so nothing here can act as you.
        self._new_client = new_client or partial(Client, proxy=proxy, delay_range=(0.2, 0.5))
        self._client: Client | None = None
        self._reading = threading.Lock()
        self._kept: dict[str, tuple[float, Any, Any]] = {}
        self.streams = threading.BoundedSemaphore(MAX_STREAMS)
        self.files = static_files()

    def creator(self, name: str, *, tz: str = "UTC", offset: int = 0, fresh: bool = False) -> dict[str, Any]:
        with self._reading:  # one profile at a time: a client can't be shared between threads
            kept = self._kept.get(name)
            if fresh or not kept or time.time() - kept[0] > KEEP_FOR:
                if self._client is None:
                    self._client = self._new_client()
                user = self._client.user_detail(unique_id=name)
                if user.private_account:
                    raise exceptions.PrivateAccount(name)
                kept = (time.time(), user, list(self._client.iter_user_posts(user.sec_uid, amount=POSTS + 3)))
                self._kept.pop(name, None)
                self._kept[name] = kept
                while len(self._kept) > MAX_KEPT:
                    self._kept.pop(next(iter(self._kept)))
        return build_report(kept[1], latest_posts(kept[2])[:POSTS], tz=zone(tz, offset), now=kept[0])

    def live(self, name: str) -> Generator[list[dict[str, Any]], None, None]:
        """Batches of LIVE events for `name`, several times a second. An empty batch is a ping."""
        items: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=5000)
        closed = threading.Event()

        def put(item: dict[str, Any] | None) -> None:
            while not closed.is_set():
                try:
                    return items.put(item, timeout=0.5)
                except queue.Full:
                    continue

        def follow() -> None:
            try:
                with self._new_client() as cl:
                    room = cl.live_user_room(name)
                    if not room.is_live:
                        raise exceptions.NotLive(f"@{name} is not LIVE")
                    put({"kind": "room", "title": room.title, "viewers": room.viewer_count, "started": room.start_time})
                    joined = time.time()
                    for ev in cl.stream_live_events(
                        room.room_id, stop=closed.is_set, recv_timeout=2.0,
                        on_reconnect=lambda retry: put({"kind": "reconnecting", "attempt": retry.attempt}),
                    ):
                        item = live_event(ev)
                        if item and time.time() - joined < SETTLING and sent_before(ev, joined - CLOCK_SLACK):
                            # Worth reading, but it didn't happen since you joined.
                            item = {**item, "earlier": True} if item["kind"] == "chat" else None
                        if item:
                            put(item)
            except Exception as exc:  # shown on the page: this thread has nobody else to tell
                try:
                    problem = explain(exc, name)
                except Exception:
                    problem = Problem("Something went wrong in the app.", f"{type(exc).__name__}: {exc}")
                put({"kind": "problem", **problem.as_dict()})
            finally:
                put(None)

        threading.Thread(target=follow, daemon=True).start()
        try:
            quiet_since = time.monotonic()
            while True:
                time.sleep(FLUSH_EVERY)
                batch: list[dict[str, Any]] = []
                done = False
                while not items.empty():
                    item = items.get()
                    if item is None:
                        done = True
                        break
                    batch.append(item)
                if batch or time.monotonic() - quiet_since > PING_EVERY:
                    quiet_since = time.monotonic()
                    yield batch
                if done:
                    return
        finally:
            closed.set()


class _Handler(BaseHTTPRequestHandler):
    server: AppServer
    server_version = "tiktokrapi"
    sys_version = ""

    def do_GET(self) -> None:
        if not self._from_here():
            return self._send(HTTPStatus.FORBIDDEN, b"This app only answers its own page.", "text/plain")
        url = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/api/creator":
            return self._creator(query)
        if url.path == "/api/live":
            return self._live(query)
        self._file(url.path)

    def _file(self, path: str) -> None:
        file = self.server.files.get(path)
        if file is None:
            missing = path == "/" and b"The app's page is missing. In a copy of the repository, run: cd web && npm install && npm run build"
            return self._send(HTTPStatus.NOT_FOUND, missing or b"Not found", "text/plain")
        data = file.read_bytes()
        if file.suffix == ".html":
            return self._send(HTTPStatus.OK, data, "text/html; charset=utf-8",
                              {"Content-Security-Policy": page_policy(data.decode())})
        kind = {".js": "text/javascript", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8"}.get(file.suffix)
        self._send(HTTPStatus.OK, data, kind or mimetypes.guess_type(file.name)[0] or "application/octet-stream")

    def _from_here(self) -> bool:
        """Only this app's own page may ask: not other websites, and not other names for this address."""
        host, origin = self.headers.get("Host", ""), self.headers.get("Origin")
        if host not in (f"127.0.0.1:{self.server.port}", f"localhost:{self.server.port}"):
            return False
        if not self.path.startswith("/api/"):
            return True
        return origin in (None, f"http://{host}") and self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin")

    def _creator(self, query: dict[str, str]) -> None:
        name = query.get("name", "")
        try:
            name = username(name)
            offset = query.get("offset", "0")
            report = self.server.creator(name, tz=query.get("tz", "UTC"), fresh="fresh" in query,
                                         offset=int(offset) if re.fullmatch(r"-?\d{1,4}", offset) else 0)
        except Exception as exc:
            problem = explain(exc, name)
            return self._json(problem.status, {"error": problem.as_dict()})
        self._json(HTTPStatus.OK, report)

    def _live(self, query: dict[str, str]) -> None:
        """A stream of event batches. Problems are sent as events, because a page can't read a failed stream."""
        self._head(HTTPStatus.OK, "text/event-stream")
        try:
            name = username(query.get("name", ""))
        except Problem as problem:
            return self._batch([{"kind": "problem", **problem.as_dict()}])
        if not self.server.streams.acquire(blocking=False):
            return self._batch([{"kind": "problem", "title": f"{MAX_STREAMS} LIVEs are already open.",
                                 "hint": "Close one of the other tabs first."}])
        batches = self.server.live(name)
        try:
            for batch in batches:
                self._batch(batch)
        except OSError:
            pass  # the page was closed
        finally:
            batches.close()
            self.server.streams.release()

    def _batch(self, batch: list[dict[str, Any]]) -> None:
        self.wfile.write(f"data: {json.dumps(batch, ensure_ascii=False)}\n\n".encode() if batch else b": ping\n\n")
        self.wfile.flush()

    def _head(self, status: int, kind: str, size: int | None = None, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        for key, value in {**HEADERS, **(extra or {})}.items():
            self.send_header(key, value)
        if size is not None:
            self.send_header("Content-Length", str(size))
        self.end_headers()

    def _send(self, status: int, data: bytes, kind: str, extra: dict[str, str] | None = None) -> None:
        self._head(status, kind, len(data), extra)
        self.wfile.write(data)

    def _json(self, status: int, data: Any) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json")

    def log_message(self, format: str, *args: Any) -> None:
        """Keep the terminal quiet."""
