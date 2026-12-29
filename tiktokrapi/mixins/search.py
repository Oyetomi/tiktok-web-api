"""Search endpoints (raw and typed)."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ..endpoints import discovery as ep_discovery
from ..pagination import paginate
from ..types import SearchSuggestion, User, Video
from ._base import _ClientMixinBase, exec_spec


def _id_key(item: Any) -> Any:
    return getattr(item, "id", item)


class SearchMixin(_ClientMixinBase):
    def search(self, keyword: str, *, cursor: int = 0, count: int = 12) -> dict[str, Any]:
        """General search raw JSON (videos + users + sounds + hashtags)."""
        return exec_spec(
            self.http, ep_discovery.build_search_general(keyword, cursor=cursor, count=count)
        )

    def search_videos(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[Video], int, bool]:
        """Search videos and return typed `(videos, next_cursor, has_more)`."""
        return ep_discovery.parse_search_videos_page(
            self.search(keyword, cursor=cursor, count=count)
        )

    def iter_search_videos(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over search results (`amount=0` iterates until exhausted)."""
        return paginate(
            lambda cur: self.search_videos(keyword, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=_id_key,
        )

    def search_users(self, keyword: str, *, cursor: int = 0, count: int = 12) -> dict[str, Any]:
        """User search raw JSON."""
        return exec_spec(
            self.http, ep_discovery.build_search_users(keyword, cursor=cursor, count=count)
        )

    def search_users_typed(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[User], int, bool]:
        """Search users and return typed `(users, next_cursor, has_more)`."""
        return ep_discovery.parse_search_users_page(
            self.search_users(keyword, cursor=cursor, count=count)
        )

    def iter_search_users(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> Iterator[User]:
        """Auto-paginating iterator over user search results."""
        return paginate(
            lambda cur: self.search_users_typed(keyword, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=_id_key,
        )

    def search_suggest(self, keyword: str) -> list[SearchSuggestion]:
        """Fetch search autocomplete suggestions via `/api/search/general/preview/`."""
        return ep_discovery.parse_search_suggest(
            exec_spec(self.http, ep_discovery.build_search_suggest(keyword))
        )
