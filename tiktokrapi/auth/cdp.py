"""Zero-dependency Chrome/Brave DevTools Protocol (CDP) session harvester.

Connects to a local browser started with `--remote-debugging-port=9222` (Brave, Chrome,
Chromium, Edge), reads all `.tiktok.com` cookies via `Network.getAllCookies` and the
exact `navigator.userAgent`, and builds a ready-to-use `ClientSettings` object.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import socket
import struct
from typing import Any
from urllib.parse import urlparse

import httpx

from ..exceptions import AuthError
from ..settings import ClientSettings, DeviceProfile

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _ws_encode_text(text: str) -> bytes:
    """Encode one masked RFC 6455 client->server text frame."""
    payload = text.encode("utf-8")
    length = len(payload)
    mask = os.urandom(4)
    header = bytearray([0x81])  # FIN=1, opcode=1 (text)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    header.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return bytes(header) + masked


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("CDP WebSocket closed unexpectedly")
        buf.extend(chunk)
    return bytes(buf)


def _ws_recv_text(sock: socket.socket) -> str:
    """Read RFC 6455 frames until a complete text message is assembled."""
    fragments = bytearray()
    while True:
        b1, b2 = _recv_exact(sock, 2)
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", _recv_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", _recv_exact(sock, 8))[0]
        mask_key = _recv_exact(sock, 4) if masked else b""
        data = _recv_exact(sock, length)
        if masked:
            data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
        if opcode == 0x8:  # close
            raise ConnectionError("CDP WebSocket closed by browser")
        if opcode == 0x9:  # ping -> pong
            sock.sendall(b"\x8a\x80" + os.urandom(4))
            continue
        if opcode in (0x1, 0x0):
            fragments.extend(data)
            if fin:
                return fragments.decode("utf-8")


class _SimpleCDPClient:
    """Minimal synchronous CDP WebSocket client (stdlib socket only)."""

    def __init__(self, ws_url: str, timeout: float = 10.0):
        parsed = urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 9222
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        self._sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(req.encode("ascii"))

        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP handshake failed")
            resp += chunk
        header_block = resp.split(b"\r\n\r\n", 1)[0].decode("latin-1")
        if "101" not in header_block.splitlines()[0]:
            raise ConnectionError(f"CDP WebSocket upgrade rejected: {header_block.splitlines()[0]}")
        expected_accept = base64.b64encode(
            hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        if expected_accept not in header_block:
            raise ConnectionError("CDP WebSocket accept key mismatch")
        self._next_id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._next_id += 1
        req_id = self._next_id
        payload = {"id": req_id, "method": method, "params": params or {}}
        self._sock.sendall(_ws_encode_text(json.dumps(payload)))
        while True:
            msg = json.loads(_ws_recv_text(self._sock))
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} failed: {msg['error']}")
                return msg.get("result") or {}

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._sock.close()

    def __enter__(self) -> _SimpleCDPClient:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def _select_cdp_target(targets: list[dict[str, Any]]) -> dict[str, Any]:
    """Prefer a TikTok page target, falling back to any page target with a WS URL."""
    pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
    for t in pages:
        if "tiktok.com" in str(t.get("url") or "").lower():
            return t
    if pages:
        return pages[0]
    raise AuthError("No debuggable page target found on CDP endpoint")


def harvest_cdp_settings(
    cdp_url: str = "http://127.0.0.1:9222",
    *,
    require_sessionid: bool = True,
    timeout: float = 10.0,
) -> ClientSettings:
    """Harvest TikTok cookies and matching User-Agent from a running CDP browser."""
    base = cdp_url.rstrip("/")
    try:
        r = httpx.get(f"{base}/json", timeout=timeout)
        r.raise_for_status()
        targets = r.json()
    except Exception as e:
        raise AuthError(
            f"Could not reach browser CDP at {base}/json ({e}). "
            "Start Brave/Chrome with --remote-debugging-port=9222."
        ) from e

    target = _select_cdp_target(targets)
    ws_url = str(target["webSocketDebuggerUrl"])

    with _SimpleCDPClient(ws_url, timeout=timeout) as cdp:
        res = cdp.call("Network.getAllCookies")
        raw_cookies = res.get("cookies") or []
        ua_res = cdp.call(
            "Runtime.evaluate",
            {"expression": "navigator.userAgent", "returnByValue": True},
        )
        ua = str((ua_res.get("result") or {}).get("value") or "")

    cookies: dict[str, str] = {}
    for c in raw_cookies:
        domain = str(c.get("domain") or "").lower()
        name = str(c.get("name") or "")
        value = str(c.get("value") or "")
        if "tiktok.com" in domain and name and value:
            cookies[name] = value

    if require_sessionid and not (cookies.get("sessionid") or cookies.get("sid_tt")):
        raise AuthError(
            f"Connected to CDP ({base}) and found {len(cookies)} TikTok cookies, "
            "but no `sessionid` — log into TikTok in that browser first."
        )

    device = DeviceProfile.mobile_android() if "Android" in ua or "Mobile" in ua else DeviceProfile.desktop_mac()
    if ua:
        device.ua = ua
        if ua.startswith("Mozilla/"):
            device.browser_version = ua[len("Mozilla/") :]

    return ClientSettings(
        cookies=cookies,
        device=device,
        verify_fp=cookies.get("s_v_web_id", ""),
    )
