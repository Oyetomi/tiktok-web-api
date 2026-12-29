"""Sans-I/O endpoint specs for likes, follows, favorites, and video management commits."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from .. import exceptions
from ..types import ActionResult, User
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


FOLLOW_CHECKS = (1.0, 2.0, 3.0)
"""Seconds to wait before each look at whether a follow took effect."""


def follow_took_effect(user: User, *, following: bool) -> bool | None:
    """Whether the profile shows the change. None when TikTok does not say."""
    if user.relation is None:
        return None
    return (user.relation in (1, 2, 3)) is following


def check_like(data: dict[str, Any], *, liked: bool) -> ActionResult:
    """Raise `ActionBlocked` when TikTok refused the like, or answered OK without counting it.

    TikTok's website reads the answer the same way: `is_digg` equal to the type that was sent means it failed.
    """
    action = "like" if liked else "unlike"
    result = check_action_response(data, action=action)
    if data.get("is_digg") == int(liked):
        raise action_ignored(data, action=action)
    return result


VISIBLE = 1
"""The `status` of a comment that everyone can see."""


def check_comment(data: dict[str, Any]) -> ActionResult:
    """Raise `ActionBlocked` when TikTok refused the comment, or took it without showing it."""
    result = check_action_response(data, action="comment")
    if (data.get("comment") or {}).get("status", VISIBLE) != VISIBLE:
        raise exceptions.ActionBlocked(
            "TikTok took the comment but isn't showing it to other people. "
            "Look for it in the TikTok app before you send it again.",
            status_msg="hidden",
            raw=data,
        )
    return result


def action_ignored(data: dict[str, Any], *, action: str) -> exceptions.ActionBlocked:
    """TikTok answers OK to follows and likes it has silently dropped."""
    return exceptions.ActionBlocked(
        f"TikTok answered OK but ignored the {action}. Try it in the TikTok app instead.",
        status_msg="ignored",
        raw=data,
    )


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
        cleanup=True,
        params={"aweme_id": video_id},
        from_page="profile",
    )


# This library: 0=public, 1=friends, 2=private. TikTok numbers these differently in each request.
_POST_VISIBILITY = {0: 0, 1: 2, 2: 1}  # publishing a post
_MODIFY_VISIBILITY = {0: 1, 1: 3, 2: 2}  # changing a published post


def _translate_visibility(visibility: int, numbers: dict[int, int]) -> int:
    if visibility not in numbers:
        raise ValueError(f"visibility must be 0 (public), 1 (friends), or 2 (private), not {visibility!r}")
    return numbers[visibility]


def post_visibility(visibility: int) -> int:
    """The number TikTok expects for `visibility` when publishing a post."""
    return _translate_visibility(visibility, _POST_VISIBILITY)


def build_modify_visibility(video_id: str, *, visibility: int) -> RequestSpec:
    return RequestSpec(
        path="/api/aweme/modify/visibility/",
        method="POST",
        cleanup=visibility != 0,
        params={"aweme_id": video_id, "type": _translate_visibility(visibility, _MODIFY_VISIBILITY)},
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
