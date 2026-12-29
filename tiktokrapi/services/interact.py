"""Synchronous and asynchronous interaction commit services (like, follow, favorite, repost, visibility, delete)."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from ..async_http import AsyncHttpClient
from ..endpoints import interact as ep_interact
from ..http import HttpClient
from ..pacing import pacer_of
from ..types import User, Video
from ._common import async_exec_spec, exec_spec
from .feeds import AsyncFeedService, FeedService
from .users import AsyncUserService, UserService


class InteractService:
    """Likes, follows, favorites, reposts, and video delete/visibility commits."""

    def __init__(
        self,
        http: HttpClient,
        *,
        users: UserService | None = None,
        feeds: FeedService | None = None,
        resolve_video_id: Callable[[str], str] | None = None,
        get_user_detail: Callable[..., User] | None = None,
        get_video_info: Callable[[str], Video] | None = None,
    ):
        self.http = http
        self.users = users if users is not None else UserService(http)
        self.feeds = feeds if feeds is not None else FeedService(http)
        self._resolve_video_id = resolve_video_id
        self._get_user_detail = get_user_detail
        self._get_video_info = get_video_info

    def _resolve_video(self, aweme_id_or_url: str) -> str:
        s = str(aweme_id_or_url).strip()
        if s.isdigit():
            return s
        if self._resolve_video_id is not None:
            return self._resolve_video_id(s)
        return self.feeds.resolve_video_id(s)

    def _resolve_follow_target(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
    ) -> tuple[str, str]:
        if user_id and sec_user_id:
            return user_id, sec_user_id
        fetch_user = self._get_user_detail or self.users.detail
        if username:
            u = fetch_user(unique_id=username.strip().lstrip("@"))
            return u.id, u.sec_uid
        if sec_user_id and not user_id:
            u = fetch_user(sec_uid=sec_user_id)
            return u.id, u.sec_uid
        raise ValueError("Provide a username, or both user_id and sec_user_id")

    def _confirm_follow(
        self, data: dict[str, Any], username: str | None, sec_uid: str, *, following: bool
    ) -> None:
        """Look at the profile until it shows the change; raise if it never does."""
        who = {"unique_id": username.strip().lstrip("@")} if username else {"sec_uid": sec_uid}
        for wait in ep_interact.FOLLOW_CHECKS:
            time.sleep(wait)
            user = (self._get_user_detail or self.users.detail)(**who)
            if ep_interact.follow_took_effect(user, following=following) is not False:
                return
        if (pacer := pacer_of(self.http)) is not None:
            pacer.pause("TikTok ignored the last follow")
        raise ep_interact.action_ignored(data, action="follow" if following else "unfollow")

    def like(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve_video(aweme_id)
        data = exec_spec(self.http, ep_interact.build_item_digg(video_id, digg_type=1))
        if check:
            ep_interact.check_like(data, liked=True)
        return data

    def unlike(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve_video(aweme_id)
        data = exec_spec(self.http, ep_interact.build_item_digg(video_id, digg_type=0))
        if check:
            ep_interact.check_like(data, liked=False)
        return data

    def follow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        uid, sec = self._resolve_follow_target(
            username, user_id=user_id, sec_user_id=sec_user_id
        )
        data = exec_spec(
            self.http, ep_interact.build_follow_user(user_id=uid, sec_user_id=sec, action_type=1)
        )
        if check:
            ep_interact.check_action_response(data, action="follow")
            self._confirm_follow(data, username, sec, following=True)
        return data

    def unfollow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        uid, sec = self._resolve_follow_target(
            username, user_id=user_id, sec_user_id=sec_user_id
        )
        data = exec_spec(
            self.http, ep_interact.build_follow_user(user_id=uid, sec_user_id=sec, action_type=0)
        )
        if check:
            ep_interact.check_action_response(data, action="unfollow")
            self._confirm_follow(data, username, sec, following=False)
        return data

    def favorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        video_id = self._resolve_video(aweme_id)
        fetch_video = self._get_video_info or self.feeds.video_info
        resolved_sec = sec_uid or fetch_video(video_id).author.sec_uid
        data = exec_spec(
            self.http, ep_interact.build_item_collect(video_id, sec_uid=resolved_sec, action=1)
        )
        if check:
            ep_interact.check_action_response(data, action="favorite")
        return data

    def unfavorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        video_id = self._resolve_video(aweme_id)
        fetch_video = self._get_video_info or self.feeds.video_info
        resolved_sec = sec_uid or fetch_video(video_id).author.sec_uid
        data = exec_spec(
            self.http, ep_interact.build_item_collect(video_id, sec_uid=resolved_sec, action=2)
        )
        if check:
            ep_interact.check_action_response(data, action="unfavorite")
        return data

    def delete_video(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve_video(aweme_id)
        data = exec_spec(self.http, ep_interact.build_delete_video(video_id))
        if check:
            ep_interact.check_action_response(data, action="delete_video")
        return data

    def visibility(
        self, aweme_id: str, *, visibility: int, check: bool = False
    ) -> dict[str, Any]:
        video_id = self._resolve_video(aweme_id)
        data = exec_spec(
            self.http, ep_interact.build_modify_visibility(video_id, visibility=visibility)
        )
        if check:
            ep_interact.check_action_response(data, action="visibility")
        return data

    def repost(self, aweme_id: str, *, text: str = "", check: bool = False) -> dict[str, Any]:
        video_id = self._resolve_video(aweme_id)
        data = exec_spec(self.http, ep_interact.build_repost_publish(video_id, text=text))
        if check:
            ep_interact.check_action_response(data, action="repost")
        return data

    def unrepost(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve_video(aweme_id)
        data = exec_spec(self.http, ep_interact.build_repost_delete(video_id))
        if check:
            ep_interact.check_action_response(data, action="unrepost")
        return data


class AsyncInteractService:
    """Native async likes, follows, favorites, reposts, and video delete/visibility commits."""

    def __init__(
        self,
        http: AsyncHttpClient,
        *,
        users: AsyncUserService | None = None,
        feeds: AsyncFeedService | None = None,
    ):
        self.http = http
        self.users = users if users is not None else AsyncUserService(http)
        self.feeds = feeds if feeds is not None else AsyncFeedService(http)

    async def _resolve_video(self, aweme_id_or_url: str) -> str:
        s = str(aweme_id_or_url).strip()
        return s if s.isdigit() else await self.feeds.resolve_video_id(s)

    async def _resolve_follow_target(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
    ) -> tuple[str, str]:
        if user_id and sec_user_id:
            return user_id, sec_user_id
        if username:
            u = await self.users.detail(unique_id=username.strip().lstrip("@"))
            return u.id, u.sec_uid
        if sec_user_id and not user_id:
            u = await self.users.detail(sec_uid=sec_user_id)
            return u.id, u.sec_uid
        raise ValueError("Provide a username, or both user_id and sec_user_id")

    async def _confirm_follow(
        self, data: dict[str, Any], username: str | None, sec_uid: str, *, following: bool
    ) -> None:
        """Look at the profile until it shows the change; raise if it never does."""
        who = {"unique_id": username.strip().lstrip("@")} if username else {"sec_uid": sec_uid}
        for wait in ep_interact.FOLLOW_CHECKS:
            await asyncio.sleep(wait)
            user = await self.users.detail(**who)
            if ep_interact.follow_took_effect(user, following=following) is not False:
                return
        if (pacer := pacer_of(self.http)) is not None:
            pacer.pause("TikTok ignored the last follow")
        raise ep_interact.action_ignored(data, action="follow" if following else "unfollow")

    async def like(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await async_exec_spec(self.http, ep_interact.build_item_digg(video_id, digg_type=1))
        if check:
            ep_interact.check_like(data, liked=True)
        return data

    async def unlike(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await async_exec_spec(self.http, ep_interact.build_item_digg(video_id, digg_type=0))
        if check:
            ep_interact.check_like(data, liked=False)
        return data

    async def follow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        uid, sec = await self._resolve_follow_target(
            username, user_id=user_id, sec_user_id=sec_user_id
        )
        data = await async_exec_spec(
            self.http, ep_interact.build_follow_user(user_id=uid, sec_user_id=sec, action_type=1)
        )
        if check:
            ep_interact.check_action_response(data, action="follow")
            await self._confirm_follow(data, username, sec, following=True)
        return data

    async def unfollow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        uid, sec = await self._resolve_follow_target(
            username, user_id=user_id, sec_user_id=sec_user_id
        )
        data = await async_exec_spec(
            self.http, ep_interact.build_follow_user(user_id=uid, sec_user_id=sec, action_type=0)
        )
        if check:
            ep_interact.check_action_response(data, action="unfollow")
            await self._confirm_follow(data, username, sec, following=False)
        return data

    async def favorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        resolved_sec = sec_uid or (await self.feeds.video_info(video_id)).author.sec_uid
        data = await async_exec_spec(
            self.http, ep_interact.build_item_collect(video_id, sec_uid=resolved_sec, action=1)
        )
        if check:
            ep_interact.check_action_response(data, action="favorite")
        return data

    async def unfavorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        resolved_sec = sec_uid or (await self.feeds.video_info(video_id)).author.sec_uid
        data = await async_exec_spec(
            self.http, ep_interact.build_item_collect(video_id, sec_uid=resolved_sec, action=2)
        )
        if check:
            ep_interact.check_action_response(data, action="unfavorite")
        return data

    async def delete_video(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await async_exec_spec(self.http, ep_interact.build_delete_video(video_id))
        if check:
            ep_interact.check_action_response(data, action="delete_video")
        return data

    async def visibility(
        self, aweme_id: str, *, visibility: int, check: bool = False
    ) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await async_exec_spec(
            self.http, ep_interact.build_modify_visibility(video_id, visibility=visibility)
        )
        if check:
            ep_interact.check_action_response(data, action="visibility")
        return data

    async def repost(
        self, aweme_id: str, *, text: str = "", check: bool = False
    ) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await async_exec_spec(self.http, ep_interact.build_repost_publish(video_id, text=text))
        if check:
            ep_interact.check_action_response(data, action="repost")
        return data

    async def unrepost(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await async_exec_spec(self.http, ep_interact.build_repost_delete(video_id))
        if check:
            ep_interact.check_action_response(data, action="unrepost")
        return data
