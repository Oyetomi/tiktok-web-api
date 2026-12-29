"""Comment Client mixin delegating to `ServiceRegistry.comments`."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ..pagination import paginate
from ..services._common import cid_key
from ..types import Comment
from ._base import _ClientMixinBase


class CommentMixin(_ClientMixinBase):
    def _resolve_aweme(self, aweme_id_or_url: str) -> str:
        s = str(aweme_id_or_url).strip()
        if s.isdigit():
            return s
        return self._services().comments._resolve(s)

    def comments(
        self, aweme_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Comment], int, bool]:
        return self._services().comments.list(aweme_id, count=count, cursor=cursor)

    def iter_comments(
        self,
        aweme_id: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> Iterator[Comment]:
        """Auto-paginating iterator over comments on a video (`amount=0` fetches all)."""
        video_id = self._resolve_aweme(aweme_id)
        return paginate(
            lambda cur: self.comments(video_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=cid_key,
        )

    def comment_replies(
        self, aweme_id: str, comment_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Comment], int, bool]:
        """List replies to a specific comment. Returns (replies, next_cursor, has_more)."""
        return self._services().comments.replies(
            aweme_id, comment_id, count=count, cursor=cursor
        )

    def iter_comment_replies(
        self,
        aweme_id: str,
        comment_id: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> Iterator[Comment]:
        """Auto-paginating iterator over replies to a comment."""
        video_id = self._resolve_aweme(aweme_id)
        return paginate(
            lambda cur: self.comment_replies(video_id, comment_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=cid_key,
        )

    def comment(
        self,
        aweme_id: str,
        text: str,
        *,
        reply_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        return self._services().comments.publish(aweme_id, text, reply_id=reply_id, check=check)

    def comment_reply(
        self, aweme_id: str, reply_id: str, text: str, *, check: bool = False
    ) -> dict[str, Any]:
        """Publish a reply to an existing comment `reply_id`."""
        return self.comment(aweme_id, text, reply_id=reply_id, check=check)

    def comment_delete(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        return self._services().comments.delete(cid=cid, aweme_id=aweme_id, check=check)

    def comment_like(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        return self._services().comments.like(cid=cid, aweme_id=aweme_id, check=check)

    def comment_unlike(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        return self._services().comments.unlike(cid=cid, aweme_id=aweme_id, check=check)
