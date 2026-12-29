"""Shared sync & async cursor-pagination helpers with stuck-cursor and deduplication guards."""
from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Hashable, Iterator
from typing import TypeVar

T = TypeVar("T")


def paginate(
    fetch_page: Callable[[int], tuple[list[T], int, bool]],
    *,
    amount: int = 0,
    start_cursor: int = 0,
    max_pages: int | None = None,
    key: Callable[[T], Hashable] | None = None,
) -> Iterator[T]:
    """Iterate across cursor-paginated TikTok endpoints safely.

    Stops cleanly when:
      - `amount` items have been yielded (`amount=0` means no item limit),
      - `max_pages` pages have been fetched,
      - the endpoint returns an empty page or `has_more` is False,
      - the server returns a stuck cursor (`next_cursor == cursor`) or a page
        with zero unseen items when `key` deduplication is enabled.
    """
    cursor = start_cursor
    yielded = 0
    pages = 0
    seen: set[Hashable] | None = set() if key is not None else None

    while True:
        if max_pages is not None and pages >= max_pages:
            break
        items, next_cursor, has_more = fetch_page(cursor)
        pages += 1
        if not items:
            break

        new_in_page = 0
        for item in items:
            if seen is not None and key is not None:
                item_key = key(item)
                if item_key in seen:
                    continue
                seen.add(item_key)
            new_in_page += 1
            yield item
            yielded += 1
            if amount and yielded >= amount:
                return

        if not has_more:
            break
        if next_cursor == cursor:
            break
        if seen is not None and new_in_page == 0:
            break
        cursor = next_cursor


def paginate_dual_cursor(
    fetch_page: Callable[[int, int], tuple[list[T], int, int, bool]],
    *,
    amount: int = 0,
    min_cursor: int = 0,
    max_cursor: int = 0,
    max_pages: int | None = None,
    key: Callable[[T], Hashable] | None = None,
) -> Iterator[T]:
    """Iterate across dual-cursor endpoints (`user_followers`, `user_following`)."""
    cur_min = min_cursor
    cur_max = max_cursor
    yielded = 0
    pages = 0
    seen: set[Hashable] | None = set() if key is not None else None

    while True:
        if max_pages is not None and pages >= max_pages:
            break
        items, next_min, next_max, has_more = fetch_page(cur_min, cur_max)
        pages += 1
        if not items:
            break

        new_in_page = 0
        for item in items:
            if seen is not None and key is not None:
                item_key = key(item)
                if item_key in seen:
                    continue
                seen.add(item_key)
            new_in_page += 1
            yield item
            yielded += 1
            if amount and yielded >= amount:
                return

        if not has_more:
            break
        if (next_min, next_max) == (cur_min, cur_max):
            break
        if seen is not None and new_in_page == 0:
            break
        cur_min, cur_max = next_min, next_max


async def async_paginate(
    fetch_page: Callable[[int], Awaitable[tuple[list[T], int, bool]]],
    *,
    amount: int = 0,
    start_cursor: int = 0,
    max_pages: int | None = None,
    key: Callable[[T], Hashable] | None = None,
) -> AsyncIterator[T]:
    """Native async equivalent of `paginate()` with identical safety guards."""
    cursor = start_cursor
    yielded = 0
    pages = 0
    seen: set[Hashable] | None = set() if key is not None else None

    while True:
        if max_pages is not None and pages >= max_pages:
            break
        items, next_cursor, has_more = await fetch_page(cursor)
        pages += 1
        if not items:
            break

        new_in_page = 0
        for item in items:
            if seen is not None and key is not None:
                item_key = key(item)
                if item_key in seen:
                    continue
                seen.add(item_key)
            new_in_page += 1
            yield item
            yielded += 1
            if amount and yielded >= amount:
                return

        if not has_more:
            break
        if next_cursor == cursor:
            break
        if seen is not None and new_in_page == 0:
            break
        cursor = next_cursor


async def async_paginate_dual_cursor(
    fetch_page: Callable[[int, int], Awaitable[tuple[list[T], int, int, bool]]],
    *,
    amount: int = 0,
    min_cursor: int = 0,
    max_cursor: int = 0,
    max_pages: int | None = None,
    key: Callable[[T], Hashable] | None = None,
) -> AsyncIterator[T]:
    """Native async equivalent of `paginate_dual_cursor()`."""
    cur_min = min_cursor
    cur_max = max_cursor
    yielded = 0
    pages = 0
    seen: set[Hashable] | None = set() if key is not None else None

    while True:
        if max_pages is not None and pages >= max_pages:
            break
        items, next_min, next_max, has_more = await fetch_page(cur_min, cur_max)
        pages += 1
        if not items:
            break

        new_in_page = 0
        for item in items:
            if seen is not None and key is not None:
                item_key = key(item)
                if item_key in seen:
                    continue
                seen.add(item_key)
            new_in_page += 1
            yield item
            yielded += 1
            if amount and yielded >= amount:
                return

        if not has_more:
            break
        if (next_min, next_max) == (cur_min, cur_max):
            break
        if seen is not None and new_in_page == 0:
            break
        cur_min, cur_max = next_min, next_max
