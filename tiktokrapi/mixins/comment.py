"""Comment endpoints."""
from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

from ..extractors import extract_comment
from ..types import Comment

if TYPE_CHECKING:
    from .. import Client


class CommentMixin:
    self: Client

    def comments(
        self, aweme_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Comment], int, bool]:
        data = self.http.request(
            "/api/comment/list/",
            params={"aweme_id": aweme_id, "count": count, "cursor": cursor},
            from_page="video",
        )
        items = [extract_comment(c) for c in data.get("comments", []) if c]
        return items, int(data.get("cursor", 0)), bool(data.get("has_more", 0))

    def iter_comments(
        self, aweme_id: str, *, amount: int = 0, page_size: int = 20
    ) -> Iterator[Comment]:
        """Auto-paginating iterator over comments on a video (`amount=0` fetches all)."""
        cursor = 0
        yielded = 0
        while True:
            comments, cursor, has_more = self.comments(aweme_id, count=page_size, cursor=cursor)
            if not comments:
                break
            for cm in comments:
                yield cm
                yielded += 1
                if amount and yielded >= amount:
                    return
            if not has_more:
                break

    def comment_replies(
        self, aweme_id: str, comment_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Comment], int, bool]:
        """List replies to a specific comment. Returns (replies, next_cursor, has_more)."""
        data = self.http.request(
            "/api/comment/list/reply/",
            params={
                "item_id": aweme_id,
                "comment_id": comment_id,
                "count": count,
                "cursor": cursor,
            },
            from_page="video",
        )
        items = [extract_comment(c) for c in (data.get("comments") or []) if c]
        return items, int(data.get("cursor", 0)), bool(data.get("has_more", 0))

    def comment(self, aweme_id: str, text: str, *, reply_id: str | None = None) -> dict:
        params: dict[str, str] = {"aweme_id": aweme_id, "text": text}
        if reply_id:
            params["reply_id"] = reply_id
        return self.http.request(
            "/api/comment/publish/",
            method="POST",
            params=params,
            from_page="fyp",
        )

    def comment_reply(self, aweme_id: str, reply_id: str, text: str) -> dict:
        """Publish a reply to an existing comment `reply_id`."""
        return self.comment(aweme_id, text, reply_id=reply_id)

    def comment_delete(self, *, cid: str, aweme_id: str) -> dict:
        return self.http.request(
            "/api/comment/delete/",
            method="POST",
            params={"cid": cid, "aweme_id": aweme_id},
            from_page="fyp",
        )

    def comment_like(self, *, cid: str, aweme_id: str) -> dict:
        return self.http.request(
            "/api/comment/digg/",
            method="POST",
            params={"cid": cid, "aweme_id": aweme_id, "digg_type": 1},
            from_page="fyp",
        )

    def comment_unlike(self, *, cid: str, aweme_id: str) -> dict:
        return self.http.request(
            "/api/comment/digg/",
            method="POST",
            params={"cid": cid, "aweme_id": aweme_id, "digg_type": 2},
            from_page="fyp",
        )
