"""Sans-I/O endpoint specs for user, follower, story, notification, and account calls."""
from __future__ import annotations

from typing import Any

from .. import exceptions
from ..extractors import extract_collections, extract_playlists, extract_user, extract_videos
from ..types import Collection, Playlist, User, Video
from . import RequestSpec


def build_account_info() -> RequestSpec:
    return RequestSpec(path="/passport/web/account/info/", from_page="fyp")


def build_account_settings() -> RequestSpec:
    return RequestSpec(
        path="/api/user/settings/",
        params={"enable_v2": "true"},
        from_page="fyp",
    )


# Group 500 holds likes, comments, and new followers together. Reading a group clears its unread
# count, whatever `is_mark_read` says.
ACTIVITY_NOTICES = '[{"count":20,"is_mark_read":0,"group":500,"max_time":0,"min_time":0}]'


def build_notifications(group_list: str = ACTIVITY_NOTICES) -> RequestSpec:
    return RequestSpec(
        path="/api/notice/multi/",
        params={"group_list": group_list},
        from_page="fyp",
    )


def build_notification_counts(*, source: int = 1) -> RequestSpec:
    """Unread notification counters per group via `/api/notice/count/` (live-verified 2026-12-29)."""
    return RequestSpec(
        path="/api/notice/count/",
        params={"source": source},
        from_page="fyp",
    )


def build_user_detail(
    *, unique_id: str | None = None, sec_uid: str | None = None
) -> RequestSpec:
    params: dict[str, str] = {}
    if unique_id:
        params["uniqueId"] = unique_id.strip().lstrip("@")
    if sec_uid:
        params["secUid"] = sec_uid
    if not params:
        raise ValueError("provide unique_id or sec_uid")
    return RequestSpec(path="/api/user/detail/", params=params, from_page="user")


def parse_user_detail(data: dict[str, Any]) -> User:
    user_info = data.get("userInfo")
    if not user_info:
        msg = str(data.get("statusMsg") or data.get("status_msg") or "user not found")
        if "private" in msg.lower():
            raise exceptions.PrivateAccount(msg)
        raise exceptions.NotFound(msg)
    return extract_user(user_info)


def build_user_posts(
    sec_uid: str,
    *,
    count: int = 16,
    cursor: int = 0,
    app_language: str = "en-US",
) -> RequestSpec:
    return RequestSpec(
        path="/api/post/item_list/",
        params={
            "secUid": sec_uid,
            "count": count,
            "cursor": cursor,
            "coverFormat": 2,
            "language": app_language,
            "needPinnedItemIds": "true",
            "post_item_list_request_type": 0,
            "video_encoding": "dash",
        },
        from_page="user",
    )


CREATOR_PAGE_LIMIT = 15  # TikTok answers "invalid count parameter" for anything higher


def build_user_posts_creator_fallback(
    sec_uid: str,
    *,
    count: int = 16,
    cursor: int = 0,
    app_language: str = "en-US",
) -> RequestSpec:
    return RequestSpec(
        path="/api/creator/item_list/",
        params={
            "secUid": sec_uid,
            "count": min(count, CREATOR_PAGE_LIMIT),
            "cursor": cursor,
            "type": 1,
            "language": app_language.split("-")[0] or "en",
        },
        from_page="user",
    )


def parse_video_list_page(data: dict[str, Any]) -> tuple[list[Video], int, bool]:
    return (
        extract_videos(data.get("itemList") or []),
        int(data.get("cursor") or 0),
        bool(data.get("hasMore", False)),
    )


def parse_creator_fallback_page(data: dict[str, Any]) -> tuple[list[Video], int, bool]:
    code = int(data.get("statusCode") or data.get("status_code") or 0)
    if code:  # without this, a refusal looks like an account with no posts
        reason = data.get("statusMsg") or data.get("status_msg") or "no reason given"
        raise exceptions.InvalidResponse(f"TikTok refused to list these posts: {reason} (code {code})")
    videos = extract_videos(data.get("itemList") or [])
    next_cursor = int(data.get("cursor") or 0)
    if not next_cursor and videos and videos[-1].create_time:
        next_cursor = videos[-1].create_time * 1000
    has_more = bool(data.get("hasMore") or data.get("hasMorePrevious", False))
    return videos, next_cursor, has_more


def build_user_reposts(sec_uid: str, *, count: int = 30, cursor: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/repost/item_list/",
        params={"secUid": sec_uid, "count": count, "cursor": cursor, "coverFormat": 2},
        from_page="user",
    )


def build_user_reposts_upvote_fallback(
    user_id: str,
    *,
    count: int = 30,
    offset: int = 0,
    scene: int = 0,
) -> RequestSpec:
    """User reposted videos via `/tiktok/v1/upvote/item/list` (`IUpvoteApi`, live-verified 2026-12-29)."""
    clean = str(user_id).strip()
    if not clean.isdigit():
        raise ValueError(f"user_id must be numeric, got {user_id!r}")
    return RequestSpec(
        path="/tiktok/v1/upvote/item/list",
        params={"user_id": clean, "offset": offset, "count": count, "scene": scene},
        from_page="user",
    )


def parse_upvote_item_list_page(
    data: dict[str, Any], *, current_offset: int = 0
) -> tuple[list[Video], int, bool]:
    items = extract_videos(data.get("aweme_list") or [])
    raw_offset = data.get("offset")
    next_offset = int(raw_offset) if raw_offset is not None else current_offset + len(items)
    return items, next_offset, bool(data.get("has_more", False))


def build_video_reposters(
    video_id: str, *, cursor: int = 0, count: int = 20, scene: int = 0
) -> RequestSpec:
    """Users who reposted a video via `/tiktok/v1/upvote/list` (`IUpvoteApi`, live-verified 2026-12-29)."""
    return RequestSpec(
        path="/tiktok/v1/upvote/list",
        params={"item_id": video_id, "cursor": cursor, "count": count, "scene": scene},
        from_page="fyp",
    )


def parse_video_reposters_page(data: dict[str, Any]) -> tuple[list[User], int, bool]:
    users: list[User] = []
    for entry in data.get("upvote_list") or data.get("upvotes") or []:
        if not isinstance(entry, dict):
            continue
        user_obj = entry.get("user") if isinstance(entry.get("user"), dict) else entry
        if isinstance(user_obj, dict):
            users.append(extract_user(user_obj))
    return users, int(data.get("cursor") or 0), bool(data.get("has_more", False))


def build_user_liked(sec_uid: str, *, count: int = 30, cursor: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/favorite/item_list/",
        params={"secUid": sec_uid, "count": count, "cursor": cursor, "coverFormat": 2},
        from_page="user",
    )


def build_user_saved(sec_uid: str, *, count: int = 30, cursor: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/user/collect/item_list/",
        params={"secUid": sec_uid, "count": count, "cursor": cursor},
        from_page="user",
    )


def build_user_playlists(sec_uid: str, *, count: int = 20, cursor: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/user/playlist/",
        params={"secUid": sec_uid, "count": count, "cursor": cursor},
        from_page="user",
    )


def parse_user_playlists_page(data: dict[str, Any]) -> tuple[list[Playlist], int, bool]:
    return (
        extract_playlists(data),
        int(data.get("cursor") or 0),
        bool(data.get("hasMore", False)),
    )


def build_blocked_users(*, count: int = 20, offset: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/block/user_list/", params={"offset": offset, "count": count}, from_page="fyp"
    )


def parse_blocked_users_page(data: dict[str, Any]) -> tuple[list[User], int, bool]:
    users = [extract_user(u) for u in data.get("userList") or [] if isinstance(u, dict)]
    return users, int(data.get("offset") or 0), bool(data.get("hasMore"))


def build_follow_requests(user_id: str, *, count: int = 20, max_time: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/user/following/request/list/",
        params={"user_id": user_id, "count": count, "max_time": max_time},
        from_page="fyp",
    )


def parse_follow_requests_page(data: dict[str, Any]) -> tuple[list[User], int, bool]:
    users = [extract_user(u) for u in data.get("request_users") or [] if isinstance(u, dict)]
    return users, int(data.get("min_time") or 0), bool(data.get("has_more"))


def build_user_collections(
    sec_uid: str, *, count: int = 30, cursor: int = 0, public_only: bool = True
) -> RequestSpec:
    return RequestSpec(
        path="/api/user/collection_list/",
        params={
            "secUid": sec_uid,
            "count": count,
            "cursor": cursor,
            "publicOnly": "true" if public_only else "false",
        },
        from_page="user",
    )


def parse_user_collections_page(data: dict[str, Any]) -> tuple[list[Collection], int, bool]:
    return extract_collections(data), int(data.get("cursor") or 0), bool(data.get("hasMore"))


def build_collection_videos(collection_id: str, *, count: int = 30, cursor: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/collection/item_list/",
        params={"collectionId": collection_id, "count": count, "cursor": cursor, "sourceType": 113},
        from_page="collection",
    )


def build_user_stories(author_id: str, *, count: int = 10, cursor: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/story/item_list/",
        params={
            "authorId": author_id,
            "count": count,
            "cursor": cursor,
            "loadBackward": "false",
        },
        from_page="user",
    )


def build_user_list(
    sec_uid: str,
    *,
    scene: int,
    count: int = 30,
    min_cursor: int = 0,
    max_cursor: int = 0,
) -> RequestSpec:
    return RequestSpec(
        path="/api/user/list/",
        params={
            "secUid": sec_uid,
            "count": count,
            "minCursor": min_cursor,
            "maxCursor": max_cursor,
            "scene": scene,
        },
        from_page="user",
    )


def parse_user_list_page(data: dict[str, Any]) -> tuple[list[User], int, int, bool]:
    users = [extract_user(u) for u in (data.get("userList") or []) if u]
    return (
        users,
        int(data.get("minCursor") or 0),
        int(data.get("maxCursor") or 0),
        bool(data.get("hasMore", False)),
    )
