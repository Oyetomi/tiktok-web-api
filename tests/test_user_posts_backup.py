"""`user_posts` when TikTok refuses the usual list and the backup has to answer."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tiktokrapi import exceptions
from tiktokrapi.endpoints import users as ep_users
from tiktokrapi.services import users as service

USUAL, BACKUP = "/api/post/item_list/", "/api/creator/item_list/"


class Http:
    """Refuses the usual list, like TikTok does, and records what was asked for."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, dict[str, Any]]] = []
        self.usual_works = self.backup_fails = False

    def answer(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        self.asked.append((path, params))
        if path == USUAL and not self.usual_works:
            raise exceptions.SignatureError("empty answer")
        if path == BACKUP and self.backup_fails:
            return {"statusCode": 10201, "statusMsg": ""}
        return {"statusCode": 0, "itemList": [{"id": "1", "desc": "a"}], "hasMorePrevious": False}

    def paths(self) -> list[str]:
        paths = [p for p, _ in self.asked]
        self.asked.clear()
        return paths


class SyncHttp(Http):
    def request(self, path: str, *, params: Any = None, **_: Any) -> dict[str, Any]:
        return self.answer(path, params)


class AsyncHttp(Http):
    async def request(self, path: str, *, params: Any = None, **_: Any) -> dict[str, Any]:
        return self.answer(path, params)


@pytest.fixture(params=["sync", "async"])
def posts(request, monkeypatch):
    """`(http, ask, clock)` for the normal and the async client."""
    clock = [1000.0]
    monkeypatch.setattr(service.time, "monotonic", lambda: clock[0])
    if request.param == "sync":
        http: Http = SyncHttp()
        users = service.UserService(http)
        return http, lambda **kw: users.posts("MS4wLjSEC", **kw), clock
    http = AsyncHttp()
    async_users = service.AsyncUserService(http)
    return http, lambda **kw: asyncio.run(async_users.posts("MS4wLjSEC", **kw)), clock


def test_the_backup_is_never_asked_for_more_than_it_gives(posts):
    http, ask, _ = posts
    ask(count=30)
    [_, (path, params)] = http.asked
    assert (path, int(params["count"])) == (BACKUP, 15)
    http.asked.clear()
    ask(count=5)
    assert int(http.asked[-1][1]["count"]) == 5


def test_a_refusal_is_an_error_and_not_an_empty_profile(posts):
    http, ask, _ = posts
    http.backup_fails = True
    with pytest.raises(exceptions.InvalidResponse, match="10201"):
        ask(count=5)


def test_the_usual_list_is_skipped_for_five_minutes_after_a_refusal(posts):
    http, ask, clock = posts
    ask(count=5)
    assert http.paths() == [USUAL, BACKUP]
    ask(count=5)
    assert http.paths() == [BACKUP]
    clock[0] += service.POSTS_BACKUP_S
    http.usual_works = True
    ask(count=5)
    assert http.paths() == [USUAL]


def test_a_failing_backup_starts_over_with_the_usual_list(posts):
    http, ask, _ = posts
    ask(count=5)
    http.backup_fails = True
    with pytest.raises(exceptions.InvalidResponse):
        ask(count=5)
    http.paths()
    http.usual_works = True
    ask(count=5)
    assert http.paths() == [USUAL]


def test_an_account_without_posts_is_still_just_empty():
    page = ep_users.parse_creator_fallback_page({"statusCode": 0, "hasMorePrevious": False})
    assert list(page[0]) == []
