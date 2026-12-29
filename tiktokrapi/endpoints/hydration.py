"""Sans-I/O HTML hydration fallback parsers (`__UNIVERSAL_DATA_FOR_REHYDRATION__`).

Live-verified on 2026-12-29:
  - `GET https://www.tiktok.com/@<unique_id>` carries `webapp.user-detail.userInfo`
    even when `/api/user/detail/` soft-rejects with malformed JS (`{ statusCode: -1 }`).
  - `GET https://www.tiktok.com/@_/video/<video_id>` carries `webapp.video-detail.itemInfo.itemStruct`.
"""
from __future__ import annotations

from .. import config, exceptions
from ..extractors import extract_hydration_scope, extract_user, extract_video
from ..types import User, Video


def user_profile_html_url(unique_id: str) -> str:
    clean = unique_id.strip().lstrip("@")
    return f"{config.API_BASE}/@{clean}"


def parse_user_detail_html(html: str, *, unique_id: str = "") -> User:
    scope = extract_hydration_scope(html)
    detail = scope.get("webapp.user-detail")
    if not isinstance(detail, dict):
        raise exceptions.InvalidResponse(
            f"HTML hydration missing webapp.user-detail for @{unique_id}"
        )
    user_info = detail.get("userInfo")
    if not isinstance(user_info, dict) or not user_info.get("user"):
        msg = str(detail.get("statusMsg") or f"user @{unique_id} not found")
        if "private" in msg.lower():
            raise exceptions.PrivateAccount(msg)
        raise exceptions.NotFound(msg)
    return extract_user(user_info)


def video_page_html_url(video_id: str) -> str:
    return f"{config.API_BASE}/@_/video/{video_id}"


def parse_video_info_html(html: str, *, video_id: str = "") -> Video:
    scope = extract_hydration_scope(html)
    detail = scope.get("webapp.video-detail")
    if not isinstance(detail, dict):
        raise exceptions.InvalidResponse(
            f"HTML hydration missing webapp.video-detail for video {video_id}"
        )
    item = (detail.get("itemInfo") or {}).get("itemStruct") if isinstance(detail.get("itemInfo"), dict) else None
    if not isinstance(item, dict) or not item:
        msg = str(detail.get("statusMsg") or f"video {video_id} not found")
        if "private" in msg.lower():
            raise exceptions.PrivateAccount(msg)
        raise exceptions.NotFound(msg)
    return extract_video(item)
