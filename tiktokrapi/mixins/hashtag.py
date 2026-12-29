"""Hashtag (challenge) Client mixin delegating to `ServiceRegistry.hashtags`."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ..types import HashtagDetail, Video
from ._base import _ClientMixinBase


class HashtagMixin(_ClientMixinBase):
    def hashtag_detail(self, name: str) -> dict[str, Any]:
        return self._services().hashtags.detail(name)

    def hashtag_info(self, name: str) -> HashtagDetail:
        """Fetch typed `HashtagDetail` (hashtag metadata + view/video counts)."""
        return self._services().hashtags.info(name)

    def _resolve_challenge_id(self, challenge_id_or_name: str) -> str:
        return self._services().hashtags.resolve_id(challenge_id_or_name)

    def hashtag_videos(
        self, challenge_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        return self._services().hashtags.videos(challenge_id, count=count, cursor=cursor)

    def iter_hashtag_videos(
        self,
        challenge_id_or_name: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over videos for a hashtag ID or `#name`."""
        return self._services().hashtags.iter_videos(
            challenge_id_or_name, amount=amount, page_size=page_size, max_pages=max_pages
        )
