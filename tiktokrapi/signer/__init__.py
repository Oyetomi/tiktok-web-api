"""URL signers: pure-Python `Signer` (default), optional `NodeSigner` subprocess, and `HttpSigner`."""
from __future__ import annotations

import atexit
import contextlib
import json
import os
import queue
import random
import subprocess
import threading
from pathlib import Path
from typing import Any

from curl_cffi import requests as curl_requests

from ..exceptions import SignerError
from .xbogus import decode_xbogus, encode_xbogus
from .xgnarly import decode_xgnarly, encode_xgnarly

SIGNER_DIR = Path(__file__).parent
WORKER = SIGNER_DIR / "worker.mjs"


class Signer:
    """Pure-Python TikTok web URL signer (`X-Bogus` + `X-Gnarly`).

    Requires no Node.js runtime or external binaries. Thread-safe via internal lock,
    maintains realistic monotonic per-session request counters, and supports both
    sync `sign()` and native async `asign()`.
    """

    def __init__(
        self,
        ua: str,
        *,
        sdk_version: str = "1.0.0.368",
        node_path: str | None = None,
    ):
        del node_path  # accepted for backwards compatibility; pure Python does not use Node
        self.ua = ua
        self._sdk_version = sdk_version
        self._lock = threading.Lock()
        self._closed = False

        base_xhr = random.randint(20, 80)
        base_fetch = random.randint(15, 60)
        self._counters: dict[str, int] = {
            "totalXHRRequests": base_xhr,
            "totalFetchRequests": base_fetch,
            "interceptedXHRRequests": max(1, base_xhr // 3),
            "interceptedFetchRequests": max(1, base_fetch // 2),
        }

    def _next_counters_locked(self) -> dict[str, int]:
        self._counters["totalFetchRequests"] += 1
        self._counters["interceptedFetchRequests"] += 1
        return dict(self._counters)

    def sign(
        self,
        url: str,
        *,
        body: str = "",
        counters: dict[str, int] | None = None,
        ubcode: int = 8,
    ) -> str:
        """Append `X-Bogus` and `X-Gnarly` to `url` and return the signed URL."""
        with self._lock:
            if self._closed:
                raise SignerError("signer has been closed")
            req_counters = dict(counters) if counters is not None else self._next_counters_locked()
            ua = self.ua

        query_str = url.split("?", 1)[1] if "?" in url else ""
        xb = encode_xbogus(query_str, ua)
        xg = encode_xgnarly(
            query_str,
            body or "",
            ua,
            req_counters,
            ubcode=ubcode,
            sdk_version=self._sdk_version,
        )
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}X-Bogus={xb}&X-Gnarly={xg}"

    async def asign(
        self,
        url: str,
        *,
        body: str = "",
        counters: dict[str, int] | None = None,
        ubcode: int = 8,
    ) -> str:
        """Native async signing interface (in-process, non-blocking microseconds)."""
        return self.sign(url, body=body, counters=counters, ubcode=ubcode)

    def ping(self) -> bool:
        return not self._closed

    def close(self) -> None:
        with self._lock:
            self._closed = True


PythonSigner = Signer


class NodeSigner:
    """Optional persistent Node.js JSON-RPC signer subprocess.

    Spawns one Node subprocess running `worker.mjs` (requires user-supplied
    `xbogus.js` and `xgnarly/encode.js`). Thread-safe via internal lock, with
    RPC timeouts, automatic subprocess restart on crash, and dynamic counters.
    """

    def __init__(
        self,
        ua: str,
        node_path: str = "node",
        startup_timeout: float = 8.0,
        rpc_timeout: float = 10.0,
        auto_restart: bool = True,
    ):
        self.ua = ua
        self._node_path = node_path
        self._startup_timeout = float(startup_timeout)
        self._rpc_timeout = float(rpc_timeout)
        self._auto_restart = bool(auto_restart)
        self._lock = threading.Lock()
        self._next_id = 0
        self._closed = False
        self._proc: subprocess.Popen[str] | None = None
        self._out_q: queue.Queue[str | None] = queue.Queue()

        base_xhr = random.randint(20, 80)
        base_fetch = random.randint(15, 60)
        self._counters: dict[str, int] = {
            "totalXHRRequests": base_xhr,
            "totalFetchRequests": base_fetch,
            "interceptedXHRRequests": max(1, base_xhr // 3),
            "interceptedFetchRequests": max(1, base_fetch // 2),
        }

        self._spawn_locked()
        atexit.register(self.close)

    @staticmethod
    def _reader_loop(stream: Any, out_q: queue.Queue[str | None]) -> None:
        try:
            for line in stream:
                out_q.put(line)
        except Exception:
            pass
        finally:
            out_q.put(None)

    def _kill_proc_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        with contextlib.suppress(Exception):
            if proc.stdin:
                proc.stdin.close()
        if proc.poll() is None:
            with contextlib.suppress(Exception):
                proc.wait(timeout=1.0)
            if proc.poll() is None:
                with contextlib.suppress(Exception):
                    proc.kill()
                    proc.wait(timeout=1.0)

    def _spawn_locked(self) -> None:
        if not WORKER.exists():
            raise SignerError(f"worker.mjs missing at {WORKER}")
        env = {**os.environ, "NODE_NO_WARNINGS": "1"}
        try:
            proc = subprocess.Popen(
                [self._node_path, str(WORKER)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=env,
            )
        except FileNotFoundError as e:
            raise SignerError(
                f"`{self._node_path}` not found. Install Node.js >= 20.19: brew install node"
            ) from e

        out_q: queue.Queue[str | None] = queue.Queue()
        reader = threading.Thread(
            target=self._reader_loop, args=(proc.stdout, out_q), daemon=True
        )
        reader.start()

        self._proc = proc
        self._out_q = out_q

        try:
            line = out_q.get(timeout=self._startup_timeout)
        except queue.Empty as e:
            self._kill_proc_locked()
            raise SignerError(
                f"signer did not become ready within {self._startup_timeout}s"
            ) from e

        if not line:
            err = ""
            if proc.stderr:
                with contextlib.suppress(Exception):
                    err = proc.stderr.read()
            self._kill_proc_locked()
            raise SignerError(f"signer did not start. stderr: {err}")

        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            self._kill_proc_locked()
            raise SignerError(f"signer returned invalid ready handshake: {line!r}") from e
        if not msg.get("ready"):
            self._kill_proc_locked()
            raise SignerError(f"signer ready handshake failed: {msg}")

    def _next_counters_locked(self) -> dict[str, int]:
        self._counters["totalFetchRequests"] += 1
        self._counters["interceptedFetchRequests"] += 1
        return dict(self._counters)

    def _rpc(self, method: str, *, _restarted: bool = False, **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            if self._closed:
                raise SignerError("signer has been closed")
            if not self._proc or self._proc.poll() is not None:
                if self._auto_restart and not _restarted:
                    self._kill_proc_locked()
                    self._spawn_locked()
                    _restarted = True
                else:
                    raise SignerError("signer subprocess died")

            self._next_id += 1
            req = {"id": self._next_id, "method": method, **kwargs}
            try:
                assert self._proc is not None and self._proc.stdin is not None
                self._proc.stdin.write(json.dumps(req) + "\n")
                self._proc.stdin.flush()
            except OSError as e:
                self._kill_proc_locked()
                if self._auto_restart and not _restarted:
                    self._spawn_locked()
                    return self._send_rpc_locked(method, kwargs)
                raise SignerError(f"signer write failed: {e}") from e

            try:
                line = self._out_q.get(timeout=self._rpc_timeout)
            except queue.Empty as e:
                self._kill_proc_locked()
                if self._auto_restart and not _restarted:
                    self._spawn_locked()
                    return self._send_rpc_locked(method, kwargs)
                raise SignerError(
                    f"signer RPC `{method}` timed out after {self._rpc_timeout}s"
                ) from e

            if not line:
                self._kill_proc_locked()
                if self._auto_restart and not _restarted:
                    self._spawn_locked()
                    return self._send_rpc_locked(method, kwargs)
                raise SignerError("signer closed stdout unexpectedly")

            return self._parse_rpc_response(line)

    def _send_rpc_locked(self, method: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        """Single retry send while holding `self._lock` right after a fresh respawn."""
        self._next_id += 1
        req = {"id": self._next_id, "method": method, **kwargs}
        assert self._proc is not None and self._proc.stdin is not None
        try:
            self._proc.stdin.write(json.dumps(req) + "\n")
            self._proc.stdin.flush()
        except OSError as e:
            self._kill_proc_locked()
            raise SignerError(f"signer write failed after restart: {e}") from e
        try:
            line = self._out_q.get(timeout=self._rpc_timeout)
        except queue.Empty as e:
            self._kill_proc_locked()
            raise SignerError(
                f"signer RPC `{method}` timed out after restart ({self._rpc_timeout}s)"
            ) from e
        if not line:
            self._kill_proc_locked()
            raise SignerError("signer closed stdout unexpectedly after restart")
        return self._parse_rpc_response(line)

    @staticmethod
    def _parse_rpc_response(line: str) -> dict[str, Any]:
        try:
            resp = json.loads(line)
        except json.JSONDecodeError as e:
            raise SignerError(f"signer returned malformed JSON: {line[:200]!r}") from e
        if not resp.get("ok"):
            raise SignerError(resp.get("error", "unknown signer error"))
        return resp

    def sign(
        self,
        url: str,
        *,
        body: str = "",
        counters: dict | None = None,
        ubcode: int = 8,
    ) -> str:
        """Append X-Bogus + X-Gnarly to URL via the Node worker. Returns signed URL."""
        with self._lock:
            req_counters = dict(counters) if counters is not None else self._next_counters_locked()
        resp = self._rpc(
            "sign",
            url=url,
            ua=self.ua,
            body=body or "",
            counters=req_counters,
            ubcode=ubcode,
        )
        return resp["signedUrl"]

    def ping(self) -> bool:
        try:
            return bool(self._rpc("ping").get("pong", False))
        except SignerError:
            return False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._kill_proc_locked()
        with contextlib.suppress(Exception):
            atexit.unregister(self.close)


class HttpSigner:
    """Pluggable HTTP signing client (`SignerProtocol`) for shared remote signing services.

    Sends `POST <endpoint>` with JSON `{"url", "ua", "body", "counters", "ubcode"}`
    and expects JSON containing `{"signedUrl": "..."}` (or `{"signed_url": "..."}`).
    """

    def __init__(
        self,
        endpoint: str,
        ua: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float = 10.0,
    ):
        self.endpoint = endpoint.strip()
        if not self.endpoint:
            raise ValueError("HttpSigner requires a non-empty endpoint URL")
        self.ua = ua
        self.headers = dict(headers or {})
        self.timeout = float(timeout)
        self._session: curl_requests.Session[Any] = curl_requests.Session()
        self._lock = threading.Lock()
        self._counters = {
            "totalXHRRequests": random.randint(20, 80),
            "totalFetchRequests": random.randint(15, 60),
            "interceptedXHRRequests": 10,
            "interceptedFetchRequests": 10,
        }

    def sign(
        self,
        url: str,
        *,
        body: str = "",
        counters: dict[str, Any] | None = None,
        ubcode: int = 8,
    ) -> str:
        with self._lock:
            self._counters["totalFetchRequests"] += 1
            self._counters["interceptedFetchRequests"] += 1
            req_counters = dict(counters) if counters is not None else dict(self._counters)
            payload = {
                "url": url,
                "ua": self.ua,
                "body": body or "",
                "counters": req_counters,
                "ubcode": ubcode,
            }
            req_headers = {"Content-Type": "application/json", **self.headers}
            try:
                resp = self._session.post(
                    self.endpoint,
                    data=json.dumps(payload),
                    headers=req_headers,
                    timeout=self.timeout,
                )
            except Exception as e:
                raise SignerError(f"HttpSigner request failed: {e}") from e
        if resp.status_code != 200:
            raise SignerError(f"HttpSigner returned {resp.status_code}: {resp.text[:200]}")
        try:
            data = resp.json()
        except Exception as e:
            raise SignerError(f"HttpSigner returned non-JSON: {e}") from e
        signed = data.get("signedUrl") or data.get("signed_url")
        if not isinstance(signed, str) or not signed:
            raise SignerError(f"HttpSigner response missing signedUrl: {data}")
        return signed

    def close(self) -> None:
        with self._lock:
            self._session.close()


__all__ = [
    "HttpSigner",
    "NodeSigner",
    "PythonSigner",
    "Signer",
    "decode_xbogus",
    "decode_xgnarly",
    "encode_xbogus",
    "encode_xgnarly",
]
