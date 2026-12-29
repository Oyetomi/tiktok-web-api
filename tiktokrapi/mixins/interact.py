"""Like, follow, favorite, and repost Client mixin delegating to `ServiceRegistry.interact`."""
from __future__ import annotations

from typing import Any

from ..endpoints.interact import check_action_response
from ._base import _ClientMixinBase

__all__ = ["InteractMixin", "check_action_response"]


class InteractMixin(_ClientMixinBase):
    def _resolve_action_video_id(self, aweme_id_or_url: str) -> str:
        return self._services().interact._resolve_video(aweme_id_or_url)

    def _resolve_follow_target(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
    ) -> tuple[str, str]:
        return self._services().interact._resolve_follow_target(
            username, user_id=user_id, sec_user_id=sec_user_id
        )

    def like(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        return self._services().interact.like(aweme_id, check=check)

    def unlike(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        return self._services().interact.unlike(aweme_id, check=check)

    def follow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        """Follow a user by `@username`, or by explicit `user_id` + `sec_user_id`."""
        return self._services().interact.follow(
            username, user_id=user_id, sec_user_id=sec_user_id, check=check
        )

    def unfollow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        """Unfollow a user by `@username`, or by explicit `user_id` + `sec_user_id`."""
        return self._services().interact.unfollow(
            username, user_id=user_id, sec_user_id=sec_user_id, check=check
        )

    def favorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        return self._services().interact.favorite(aweme_id, sec_uid=sec_uid, check=check)

    def unfavorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        return self._services().interact.unfavorite(aweme_id, sec_uid=sec_uid, check=check)

    def repost(self, aweme_id: str, *, text: str = "", check: bool = False) -> dict[str, Any]:
        """Repost a video via `/tiktok/v1/upvote/publish` (APK-verified `IUpvoteApi`)."""
        return self._services().interact.repost(aweme_id, text=text, check=check)

    def unrepost(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        """Remove a repost via `/tiktok/v1/upvote/delete` (APK-verified `IUpvoteApi`)."""
        return self._services().interact.unrepost(aweme_id, check=check)
