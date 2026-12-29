"""Like, follow, favorite — all are POST commits."""
from __future__ import annotations

from typing import Any

from ..endpoints import interact as ep_interact
from ..endpoints.interact import check_action_response
from ._base import _ClientMixinBase, exec_spec

__all__ = ["InteractMixin", "check_action_response"]


class InteractMixin(_ClientMixinBase):
    def _resolve_action_video_id(self, aweme_id_or_url: str) -> str:
        s = str(aweme_id_or_url).strip()
        if s.isdigit():
            return s
        resolver = getattr(self, "resolve_video_id", None)
        if callable(resolver):
            return str(resolver(s))
        return s

    def _resolve_follow_target(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
    ) -> tuple[str, str]:
        if user_id and sec_user_id:
            return user_id, sec_user_id
        if username:
            user = self.user_detail(unique_id=username.strip().lstrip("@"))
            return user.id, user.sec_uid
        if sec_user_id and not user_id:
            user = self.user_detail(sec_uid=sec_user_id)
            return user.id, user.sec_uid
        raise ValueError("Provide a username, or both user_id and sec_user_id")

    def like(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve_action_video_id(aweme_id)
        data = exec_spec(self.http, ep_interact.build_item_digg(video_id, digg_type=1))
        if check:
            check_action_response(data, action="like")
        return data

    def unlike(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve_action_video_id(aweme_id)
        data = exec_spec(self.http, ep_interact.build_item_digg(video_id, digg_type=0))
        if check:
            check_action_response(data, action="unlike")
        return data

    def follow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        """Follow a user by `@username`, or by explicit `user_id` + `sec_user_id`."""
        uid, sec = self._resolve_follow_target(
            username, user_id=user_id, sec_user_id=sec_user_id
        )
        data = exec_spec(
            self.http, ep_interact.build_follow_user(user_id=uid, sec_user_id=sec, action_type=1)
        )
        if check:
            check_action_response(data, action="follow")
        return data

    def unfollow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        """Unfollow a user by `@username`, or by explicit `user_id` + `sec_user_id`."""
        uid, sec = self._resolve_follow_target(
            username, user_id=user_id, sec_user_id=sec_user_id
        )
        data = exec_spec(
            self.http, ep_interact.build_follow_user(user_id=uid, sec_user_id=sec, action_type=0)
        )
        if check:
            check_action_response(data, action="unfollow")
        return data

    def favorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        video_id = self._resolve_action_video_id(aweme_id)
        resolved_sec = sec_uid or self.video_info(video_id).author.sec_uid
        data = exec_spec(
            self.http, ep_interact.build_item_collect(video_id, sec_uid=resolved_sec, action=1)
        )
        if check:
            check_action_response(data, action="favorite")
        return data

    def unfavorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        video_id = self._resolve_action_video_id(aweme_id)
        resolved_sec = sec_uid or self.video_info(video_id).author.sec_uid
        data = exec_spec(
            self.http, ep_interact.build_item_collect(video_id, sec_uid=resolved_sec, action=2)
        )
        if check:
            check_action_response(data, action="unfavorite")
        return data

    def repost(self, aweme_id: str, *, text: str = "", check: bool = False) -> dict[str, Any]:
        """Repost a video via `/tiktok/v1/upvote/publish` (APK-verified `IUpvoteApi`)."""
        video_id = self._resolve_action_video_id(aweme_id)
        data = exec_spec(self.http, ep_interact.build_repost_publish(video_id, text=text))
        if check:
            check_action_response(data, action="repost")
        return data

    def unrepost(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        """Remove a repost via `/tiktok/v1/upvote/delete` (APK-verified `IUpvoteApi`)."""
        video_id = self._resolve_action_video_id(aweme_id)
        data = exec_spec(self.http, ep_interact.build_repost_delete(video_id))
        if check:
            check_action_response(data, action="unrepost")
        return data
