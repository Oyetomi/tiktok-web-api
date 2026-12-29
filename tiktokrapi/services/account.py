"""Synchronous and asynchronous changes to your own account."""
from __future__ import annotations

from typing import Any

from ..async_http import AsyncHttpClient
from ..endpoints import account as ep_account
from ..endpoints.interact import check_action_response
from ..http import HttpClient
from ._common import async_exec_spec, exec_spec
from .users import AsyncUserService, UserService


class AccountService:
    """Switch between public and private, block people, and answer follow requests."""

    def __init__(self, http: HttpClient, *, users: UserService | None = None):
        self.http = http
        self.users = users if users is not None else UserService(http)

    def _csrf(self) -> str:
        return str((getattr(self.http, "cookies", None) or {}).get("tt_csrf_token") or "")

    def set_private(self, private: bool, *, check: bool = False) -> dict[str, Any]:
        data = exec_spec(self.http, ep_account.build_set_private(private, csrf_token=self._csrf()))
        if check:
            check_action_response(data, action="privacy change")
        return data

    def block(self, user: str, *, check: bool = False) -> dict[str, Any]:
        sec_uid = self.users.resolve_sec_uid(user)
        data = exec_spec(self.http, ep_account.build_block_user(sec_uid, block=True))
        if check:
            check_action_response(data, action="block")
        return data

    def unblock(self, user: str, *, check: bool = False) -> dict[str, Any]:
        sec_uid = self.users.resolve_sec_uid(user)
        data = exec_spec(self.http, ep_account.build_block_user(sec_uid, block=False))
        if check:
            check_action_response(data, action="unblock")
        return data

    def accept_follow_request(self, user: str, *, check: bool = False) -> dict[str, Any]:
        user_id = self.users.resolve_numeric_user_id(user)
        data = exec_spec(self.http, ep_account.build_answer_follow_request(user_id, accept=True))
        if check:
            check_action_response(data, action="accepting the follow request")
        return data

    def decline_follow_request(self, user: str, *, check: bool = False) -> dict[str, Any]:
        user_id = self.users.resolve_numeric_user_id(user)
        data = exec_spec(self.http, ep_account.build_answer_follow_request(user_id, accept=False))
        if check:
            check_action_response(data, action="declining the follow request")
        return data


class AsyncAccountService:
    """Switch between public and private, block people, and answer follow requests."""

    def __init__(self, http: AsyncHttpClient, *, users: AsyncUserService | None = None):
        self.http = http
        self.users = users if users is not None else AsyncUserService(http)

    def _csrf(self) -> str:
        return str((getattr(self.http, "cookies", None) or {}).get("tt_csrf_token") or "")

    async def set_private(self, private: bool, *, check: bool = False) -> dict[str, Any]:
        data = await async_exec_spec(self.http, ep_account.build_set_private(private, csrf_token=self._csrf()))
        if check:
            check_action_response(data, action="privacy change")
        return data

    async def block(self, user: str, *, check: bool = False) -> dict[str, Any]:
        sec_uid = await self.users.resolve_sec_uid(user)
        data = await async_exec_spec(self.http, ep_account.build_block_user(sec_uid, block=True))
        if check:
            check_action_response(data, action="block")
        return data

    async def unblock(self, user: str, *, check: bool = False) -> dict[str, Any]:
        sec_uid = await self.users.resolve_sec_uid(user)
        data = await async_exec_spec(self.http, ep_account.build_block_user(sec_uid, block=False))
        if check:
            check_action_response(data, action="unblock")
        return data

    async def accept_follow_request(self, user: str, *, check: bool = False) -> dict[str, Any]:
        user_id = await self.users.resolve_numeric_user_id(user)
        data = await async_exec_spec(self.http, ep_account.build_answer_follow_request(user_id, accept=True))
        if check:
            check_action_response(data, action="accepting the follow request")
        return data

    async def decline_follow_request(self, user: str, *, check: bool = False) -> dict[str, Any]:
        user_id = await self.users.resolve_numeric_user_id(user)
        data = await async_exec_spec(self.http, ep_account.build_answer_follow_request(user_id, accept=False))
        if check:
            check_action_response(data, action="declining the follow request")
        return data
