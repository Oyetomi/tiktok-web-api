"""Sans-I/O endpoint specs for comments and comment replies."""
from __future__ import annotations

from typing import Any

from ..extractors import extract_comment
from ..types import Comment
from . import RequestSpec


def build_comments(video_id: str, *, count: int = 20, cursor: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/comment/list/",
        params={"aweme_id": video_id, "count": count, "cursor": cursor},
        from_page="video",
    )


def build_comment_replies(
    video_id: str, comment_id: str, *, count: int = 20, cursor: int = 0
) -> RequestSpec:
    return RequestSpec(
        path="/api/comment/list/reply/",
        params={
            "item_id": video_id,
            "comment_id": comment_id,
            "count": count,
            "cursor": cursor,
        },
        from_page="video",
    )


def parse_comments_page(data: dict[str, Any]) -> tuple[list[Comment], int, bool]:
    items = [extract_comment(c) for c in (data.get("comments") or []) if c]
    return items, int(data.get("cursor") or 0), bool(data.get("has_more", 0))


def build_comment_publish(
    video_id: str, text: str, *, reply_id: str | None = None
) -> RequestSpec:
    params: dict[str, str] = {"aweme_id": video_id, "text": text}
    if reply_id:
        params["reply_id"] = reply_id
    return RequestSpec(
        path="/api/comment/publish/",
        method="POST",
        params=params,
        from_page="fyp",
    )


def build_comment_delete(*, cid: str, video_id: str) -> RequestSpec:
    return RequestSpec(
        path="/api/comment/delete/",
        method="POST",
        cleanup=True,
        params={"cid": cid, "aweme_id": video_id},
        from_page="fyp",
    )


def build_comment_digg(*, cid: str, video_id: str, digg_type: int) -> RequestSpec:
    return RequestSpec(
        path="/api/comment/digg/",
        method="POST",
        params={"cid": cid, "aweme_id": video_id, "digg_type": digg_type},
        from_page="fyp",
    )
