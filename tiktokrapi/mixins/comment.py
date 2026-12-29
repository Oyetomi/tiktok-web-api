"""Comment endpoints."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ..endpoints import comments as ep_comments
from ..endpoints.interact import check_action_response
from ..pagination import paginate
from ..types import Comment
from ._base import _ClientMixinBase, exec_spec


def _cid_key(item: Any) -> Any:
    return getattr(item, "cid", item)


class CommentMixin(_ClientMixinBase):
    def _resolve_aweme(self, aweme_id_or_url: str) -> str:
        s = str(aweme_id_or_url).strip()
        if s.isdigit():
            return s
        resolver = getattr(self, "resolve_video_id", None)
        if callable(resolver):
            return str(resolver(s))
        return s

    def comments(
        self, aweme_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Comment], int, bool]:
        video_id = self._resolve_aweme(aweme_id)
        data = exec_spec(
            self.http, ep_comments.build_comments(video_id, count=count, cursor=cursor)
        )
        return ep_comments.parse_comments_page(data)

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
            key=_cid_key,
        )

    def comment_replies(
        self, aweme_id: str, comment_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Comment], int, bool]:
        """List replies to a specific comment. Returns (replies, next_cursor, has_more)."""
        video_id = self._resolve_aweme(aweme_id)
        data = exec_spec(
            self.http,
            ep_comments.build_comment_replies(video_id, comment_id, count=count, cursor=cursor),
        )
        return ep_comments.parse_comments_page(data)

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
            key=_cid_key,
        )

    def comment(
        self,
        aweme_id: str,
        text: str,
        *,
        reply_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        video_id = self._resolve_aweme(aweme_id)
        data = exec_spec(
            self.http, ep_comments.build_comment_publish(video_id, text, reply_id=reply_id)
        )
        if check:
            check_action_response(data, action="comment")
        return data

    def comment_reply(
        self, aweme_id: str, reply_id: str, text: str, *, check: bool = False
    ) -> dict[str, Any]:
        """Publish a reply to an existing comment `reply_id`."""
        return self.comment(aweme_id, text, reply_id=reply_id, check=check)

    def comment_delete(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve_aweme(aweme_id)
        data = exec_spec(self.http, ep_comments.build_comment_delete(cid=cid, video_id=video_id))
        if check:
            check_action_response(data, action="comment_delete")
        return data

    def comment_like(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve_aweme(aweme_id)
        data = exec_spec(
            self.http, ep_comments.build_comment_digg(cid=cid, video_id=video_id, digg_type=1)
        )
        if check:
            check_action_response(data, action="comment_like")
        return data

    def comment_unlike(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve_aweme(aweme_id)
        data = exec_spec(
            self.http, ep_comments.build_comment_digg(cid=cid, video_id=video_id, digg_type=2)
        )
        if check:
            check_action_response(data, action="comment_unlike")
        return data
