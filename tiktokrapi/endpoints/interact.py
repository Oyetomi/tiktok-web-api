"""Sans-I/O endpoint specs for likes, follows, favorites, and video management commits."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from .. import exceptions
from ..types import ActionResult
from . import RequestSpec


def check_action_response(data: dict[str, Any], *, action: str = "action") -> ActionResult:
    """Validate a TikTok write-action JSON payload and raise `ActionBlocked` on non-zero status_code."""
    result = ActionResult.from_raw(data)
    if not result.ok:
        raise exceptions.ActionBlocked(
            f"TikTok rejected {action} (status_code={result.status_code}): "
            f"{result.status_msg or 'request rejected'}",
            status_code=result.status_code,
            status_msg=result.status_msg,
            raw=result.raw,
        )
    return result


def build_item_digg(video_id: str, *, digg_type: int) -> RequestSpec:
    return RequestSpec(
        path="/api/commit/item/digg/",
        method="POST",
        params={"aweme_id": video_id, "type": digg_type},
        from_page="fyp",
    )


def build_follow_user(*, user_id: str, sec_user_id: str, action_type: int) -> RequestSpec:
    return RequestSpec(
        path="/api/commit/follow/user/",
        method="POST",
        params={
            "user_id": user_id,
            "sec_user_id": sec_user_id,
            "action_type": action_type,
            "channel_id": 0,
            "from": 18,
            "fromWeb": 1,
            "from_pre": 0,
            "type": 1,
        },
        from_page="fyp",
    )


def build_item_collect(video_id: str, *, sec_uid: str, action: int) -> RequestSpec:
    return RequestSpec(
        path="/api/item/collect/",
        method="POST",
        params={"itemId": video_id, "secUid": sec_uid, "action": action},
        from_page="fyp",
    )


def build_delete_video(video_id: str) -> RequestSpec:
    return RequestSpec(
        path="/api/aweme/delete/",
        method="POST",
        params={"aweme_id": video_id},
        from_page="profile",
    )


def build_modify_visibility(video_id: str, *, visibility: int) -> RequestSpec:
    return RequestSpec(
        path="/api/aweme/modify/visibility/",
        method="POST",
        params={"aweme_id": video_id, "type": visibility},
        from_page="profile",
    )


def build_repost_publish(video_id: str, *, text: str = "") -> RequestSpec:
    """Repost a video via `/tiktok/v1/upvote/publish` (`IUpvoteApi`, APK-verified `classes7.dex`)."""
    form: dict[str, Any] = {"item_id": video_id}
    if text:
        form["text"] = text
    return RequestSpec(
        path="/tiktok/v1/upvote/publish",
        method="POST",
        body=urlencode(form),
        from_page="fyp",
    )


def build_repost_delete(video_id: str) -> RequestSpec:
    """Remove a repost via `/tiktok/v1/upvote/delete` (`IUpvoteApi`, APK-verified `classes7.dex`)."""
    return RequestSpec(
        path="/tiktok/v1/upvote/delete",
        method="POST",
        body=urlencode({"item_id": video_id}),
        from_page="fyp",
    )
