"""Hashtag (challenge) endpoints."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ..endpoints import discovery as ep_discovery
from ..endpoints import users as ep_users
from ..pagination import paginate
from ..types import HashtagDetail, Video
from ._base import _ClientMixinBase, exec_spec


def _video_key(item: Any) -> Any:
    return getattr(item, "id", item)


class HashtagMixin(_ClientMixinBase):
    def hashtag_detail(self, name: str) -> dict[str, Any]:
        return exec_spec(self.http, ep_discovery.build_hashtag_detail(name))

    def hashtag_info(self, name: str) -> HashtagDetail:
        """Fetch typed `HashtagDetail` (hashtag metadata + view/video counts)."""
        return ep_discovery.parse_hashtag_info(self.hashtag_detail(name), name=name)

    def _resolve_challenge_id(self, challenge_id_or_name: str) -> str:
        cid = challenge_id_or_name.strip().lstrip("#")
        if cid.isdigit():
            return cid
        return ep_discovery.extract_challenge_id(
            self.hashtag_detail(cid), raw_name=challenge_id_or_name
        )

    def hashtag_videos(
        self, challenge_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        cid = self._resolve_challenge_id(challenge_id)
        data = exec_spec(
            self.http, ep_discovery.build_hashtag_videos(cid, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    def iter_hashtag_videos(
        self,
        challenge_id_or_name: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over videos for a hashtag ID or `#name`."""
        cid = self._resolve_challenge_id(challenge_id_or_name)
        return paginate(
            lambda cur: self.hashtag_videos(cid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_video_key,
        )
