"""Sans-I/O endpoint specs for TikTok LIVE / Webcast.

Live-verified (2026-12-29):
  - `/api-live/user/room/`
  - `/api/search/live/full/`
  - `webcast.tiktok.com/webcast/room/info/`
  - `webcast.tiktok.com/webcast/room/mget_info/`
  - `webcast.tiktok.com/webcast/room/check_alive/`
  - `webcast.tiktok.com/webcast/gift/list/`
  - `webcast.tiktok.com/webcast/im/fetch/` (signed protobuf `ProtoMessageFetchResult`)
  - `wss://webcast-ws.tiktok.com/webcast/im/ws_proxy/ws_reuse_supplement/` (`PushFrame` WS stream)

APK-verified (`tiktok-48-4-2.apk`, `classes32.dex`):
  - `webcast.tiktok.com/webcast/room/chat/` (send LIVE chat message)
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlencode

from .. import exceptions
from ..extractors import (
    extract_live_gifts,
    extract_live_room_from_user_api,
    extract_live_room_from_webcast,
)
from ..types import LiveGift, LiveRoom
from . import RequestSpec
from .discovery import WEB_SEARCH_CODE

WEBCAST_BASE = "https://webcast.tiktok.com"


def _normalize_room_ids(room_ids: str | Iterable[str]) -> list[str]:
    if isinstance(room_ids, str):
        raw = [part.strip() for part in room_ids.split(",")]
    else:
        raw = [str(part).strip() for part in room_ids]
    cleaned = [r for r in raw if r]
    if not cleaned:
        raise ValueError("provide at least one numeric room_id")
    for r in cleaned:
        if not r.isdigit():
            raise ValueError(f"room_id must be numeric, got {r!r}")
    return cleaned


def build_live_user_room(unique_id: str, *, source_type: int = 54) -> RequestSpec:
    clean = unique_id.strip().lstrip("@")
    if not clean:
        raise ValueError("provide a TikTok username")
    return RequestSpec(
        path="/api-live/user/room/",
        params={"uniqueId": clean, "sourceType": source_type},
        from_page="live",
    )


def parse_live_user_room(data: dict[str, Any], *, unique_id: str = "") -> LiveRoom:
    inner = data.get("data")
    if not isinstance(inner, dict) or not (inner.get("user") or inner.get("liveRoom")):
        msg = str(data.get("message") or data.get("statusMsg") or f"live user @{unique_id} not found")
        raise exceptions.NotFound(msg)
    return extract_live_room_from_user_api(data)


def webcast_room_info_url(room_id: str) -> str:
    clean = str(room_id).strip()
    if not clean.isdigit():
        raise ValueError(f"room_id must be numeric, got {room_id!r}")
    return f"{WEBCAST_BASE}/webcast/room/info/?aid=1988&room_id={clean}"


def parse_webcast_room_info(data: dict[str, Any], *, room_id: str = "") -> LiveRoom:
    inner = data.get("data")
    if not isinstance(inner, dict) or not (inner.get("id_str") or inner.get("id")):
        msg = str(
            (inner.get("prompts") if isinstance(inner, dict) else None)
            or data.get("message")
            or f"live room {room_id} not found"
        )
        raise exceptions.NotFound(msg)
    return extract_live_room_from_webcast(data)


def webcast_mget_room_info_url(room_ids: str | Iterable[str]) -> str:
    cleaned = _normalize_room_ids(room_ids)
    return f"{WEBCAST_BASE}/webcast/room/mget_info/?{urlencode({'aid': 1988, 'room_ids': ','.join(cleaned)})}"


def parse_webcast_mget_room_info(data: dict[str, Any]) -> dict[str, LiveRoom]:
    inner = data.get("data")
    if not isinstance(inner, dict):
        return {}
    out: dict[str, LiveRoom] = {}
    for rid, raw in inner.items():
        if isinstance(raw, dict):
            room = extract_live_room_from_webcast(raw)
            if not room.room_id:
                room.room_id = str(rid)
            out[str(rid)] = room
    return out


def webcast_check_alive_url(room_ids: str | Iterable[str]) -> str:
    cleaned = _normalize_room_ids(room_ids)
    return f"{WEBCAST_BASE}/webcast/room/check_alive/?{urlencode({'aid': 1988, 'room_ids': ','.join(cleaned)})}"


def parse_webcast_check_alive(data: dict[str, Any]) -> dict[str, bool]:
    items = data.get("data")
    if not isinstance(items, list):
        return {}
    out: dict[str, bool] = {}
    for entry in items:
        if not isinstance(entry, dict):
            continue
        rid = str(entry.get("room_id_str") or entry.get("room_id") or "")
        if rid:
            out[rid] = bool(entry.get("alive", False))
    return out


def webcast_gift_list_url(room_id: str) -> str:
    clean = str(room_id).strip()
    if not clean.isdigit():
        raise ValueError(f"room_id must be numeric, got {room_id!r}")
    return f"{WEBCAST_BASE}/webcast/gift/list/?aid=1988&room_id={clean}"


def parse_webcast_gift_list(data: dict[str, Any]) -> list[LiveGift]:
    return extract_live_gifts(data)


def webcast_im_fetch_url(
    room_id: str,
    *,
    cursor: str = "",
    internal_ext: str = "",
    fetch_rule: int = 1,
    last_rtt: int = 0,
    device_id: str = "",
    user_id: str = "",
    history_comment_count: int = 6,
    base_params: dict[str, Any] | None = None,
    extra_params: dict[str, Any] | None = None,
) -> str:
    """Build `/webcast/im/fetch/` protobuf poll URL (live-verified 2026-12-29).

    Must be signed via the client's `Signer` (`X-Bogus`/`X-Gnarly` + `msToken`)
    with `device_platform=web` and `compress=gzip` to receive `application/x-protobuf`.
    """
    clean = str(room_id).strip()
    if not clean.isdigit():
        raise ValueError(f"room_id must be numeric, got {room_id!r}")
    params: dict[str, Any] = dict(base_params) if base_params else {}
    params.update({
        "aid": "1988",
        "app_language": params.get("app_language") or "en",
        "app_name": "tiktok_web",
        "compress": "gzip",
        "cursor": cursor,
        "device_platform": "web",
        "did_rule": "3",
        "fetch_rule": str(fetch_rule),
        "history_comment_count": str(history_comment_count),
        "identity": "audience",
        "internal_ext": internal_ext,
        "last_rtt": str(last_rtt),
        "live_id": "12",
        "resp_content_type": "protobuf",
        "room_id": clean,
        "version_code": "270000",
    })
    if device_id and not params.get("device_id"):
        params["device_id"] = device_id
    if user_id:
        params["user_id"] = user_id
    if extra_params:
        params.update(extra_params)
    return f"{WEBCAST_BASE}/webcast/im/fetch/?{urlencode(params)}"


def webcast_ws_url(
    *,
    push_server: str,
    room_id: str,
    cursor: str = "",
    internal_ext: str = "",
    route_params: dict[str, str] | None = None,
    heartbeat_duration: int = 10000,
    ua: str = "",
    app_language: str = "en",
    browser_language: str = "en-US",
    browser_platform: str = "MacIntel",
    tz_name: str = "UTC",
    screen_width: int = 1440,
    screen_height: int = 900,
) -> str:
    """Build WebSocket push URL from a `WebcastFetchResult` handshake (live-verified 2026-12-29)."""
    if not push_server or not push_server.startswith(("ws://", "wss://")):
        raise ValueError(f"invalid push_server URL: {push_server!r}")
    clean = str(room_id).strip()
    if not clean.isdigit():
        raise ValueError(f"room_id must be numeric, got {room_id!r}")
    browser_version = ua.removeprefix("Mozilla/") if ua else "5.0"
    params: dict[str, Any] = {
        "aid": "1988",
        "app_language": app_language,
        "app_name": "tiktok_web",
        "browser_language": browser_language,
        "browser_name": "Mozilla",
        "browser_online": "true",
        "browser_platform": browser_platform,
        "browser_version": browser_version,
        "compress": "gzip",
        "cookie_enabled": "true",
        "cursor": cursor,
        "debug": "false",
        "device_platform": "web",
        "heartbeatDuration": str(heartbeat_duration or 10000),
        "host": WEBCAST_BASE,
        "identity": "audience",
        "internal_ext": internal_ext,
        "live_id": "12",
        "room_id": clean,
        "screen_height": str(screen_height),
        "screen_width": str(screen_width),
        "tz_name": tz_name,
        "update_version_code": "2.0.0",
        "version_code": "270000",
        "webcast_sdk_version": "2.0.0",
    }
    if route_params:
        for k, v in route_params.items():
            params[k] = v
    sep = "&" if "?" in push_server else "?"
    return f"{push_server}{sep}{urlencode(params)}"


def webcast_chat_send_url() -> str:
    """Return `/webcast/room/chat/` URL (`CommentApi.sendTextMessage`, `classes32.dex`)."""
    return f"{WEBCAST_BASE}/webcast/room/chat/?aid=1988"


def build_webcast_chat_payload(room_id: str, content: str) -> dict[str, str]:
    clean = str(room_id).strip()
    if not clean.isdigit():
        raise ValueError(f"room_id must be numeric, got {room_id!r}")
    if not content or not content.strip():
        raise ValueError("chat content must not be empty")
    return {"room_id": clean, "content": content}


def build_search_live(keyword: str, *, cursor: int = 0, count: int = 12) -> RequestSpec:
    return RequestSpec(
        path="/api/search/live/full/",
        params={
            "keyword": keyword,
            "cursor": cursor,
            "offset": cursor,
            "count": count,
            "device_type": "web_h265",
            "is_non_personalized_search": 0,
            "web_search_code": WEB_SEARCH_CODE,
        },
        from_page="search",
    )


def parse_search_live_page(data: dict[str, Any]) -> tuple[list[LiveRoom], int, bool]:
    rooms: list[LiveRoom] = []
    for entry in data.get("data") or []:
        if not isinstance(entry, dict):
            continue
        live_info = entry.get("live_info")
        if not isinstance(live_info, dict):
            continue
        raw_str = live_info.get("raw_data")
        if isinstance(raw_str, str) and raw_str.startswith("{"):
            try:
                raw_obj = json.loads(raw_str)
            except Exception:
                continue
            if isinstance(raw_obj, dict):
                rooms.append(extract_live_room_from_webcast(raw_obj))
    return rooms, int(data.get("cursor") or 0), bool(data.get("has_more", 0))
