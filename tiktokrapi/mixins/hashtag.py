"""Hashtag (challenge) endpoints."""
from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

from .. import exceptions
from ..extractors import extract_videos
from ..types import Video

if TYPE_CHECKING:
    from .. import Client


class HashtagMixin:
    self: Client

    def hashtag_detail(self, name: str) -> dict:
        return self.http.request(
            "/api/challenge/detail/",
            params={"challengeName": name.strip().lstrip("#")},
            from_page="hashtag",
        )

    def hashtag_videos(
        self, challenge_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        cid = challenge_id.strip().lstrip("#")
        if not cid.isdigit():
            detail = self.hashtag_detail(cid)
            cid = str((detail.get("challengeInfo") or {}).get("challenge", {}).get("id") or "")
            if not cid:
                raise exceptions.NotFound(f"hashtag {challenge_id!r} not found")
        data = self.http.request(
            "/api/challenge/item_list/",
            params={"challengeID": cid, "count": count, "cursor": cursor},
            from_page="hashtag",
        )
        return (
            extract_videos(data.get("itemList", [])),
            int(data.get("cursor", 0)),
            bool(data.get("hasMore", False)),
        )

    def iter_hashtag_videos(
        self, challenge_id_or_name: str, *, amount: int = 0, page_size: int = 30
    ) -> Iterator[Video]:
        """Auto-paginating iterator over videos for a hashtag ID or `#name`."""
        cursor = 0
        yielded = 0
        cid = challenge_id_or_name.strip().lstrip("#")
        if not cid.isdigit():
            detail = self.hashtag_detail(cid)
            cid = str((detail.get("challengeInfo") or {}).get("challenge", {}).get("id") or "")
            if not cid:
                raise exceptions.NotFound(f"hashtag {challenge_id_or_name!r} not found")
        while True:
            videos, cursor, has_more = self.hashtag_videos(cid, count=page_size, cursor=cursor)
            if not videos:
                break
            for v in videos:
                yield v
                yielded += 1
                if amount and yielded >= amount:
                    return
            if not has_more:
                break
