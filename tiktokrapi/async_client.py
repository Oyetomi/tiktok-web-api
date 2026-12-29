"""Async facade over `Client` for FastAPI, Discord, Telegram, and asyncio workloads."""
from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from . import Client


class AsyncClient:
    """Non-blocking asyncio wrapper around `Client`.

    Usage:
        async with AsyncClient.from_settings("settings.json") as cl:
            user = await cl.user_detail(unique_id="khaby.lame")
            async for video in cl.iter_user_posts("@khaby.lame", amount=10):
                print(video.url)
    """

    def __init__(self, *args: Any, _sync_client: Client | None = None, **kwargs: Any):
        self._client = _sync_client if _sync_client is not None else Client(*args, **kwargs)

    @property
    def sync(self) -> Client:
        """Access the underlying synchronous `Client` directly."""
        return self._client

    @classmethod
    def from_settings(cls, path: str | Path, **kwargs: Any) -> AsyncClient:
        return cls(_sync_client=Client.from_settings(path, **kwargs))

    @classmethod
    def from_session(cls, path: str | Path, **kwargs: Any) -> AsyncClient:
        return cls(_sync_client=Client.from_session(path, **kwargs))

    @classmethod
    def from_cdp(cls, cdp_url: str = "http://127.0.0.1:9222", **kwargs: Any) -> AsyncClient:
        return cls(_sync_client=Client.from_cdp(cdp_url, **kwargs))

    def use(self, plugin: Any) -> AsyncClient:
        self._client.use(plugin)
        return self

    def detach(self, plugin: Any) -> AsyncClient:
        self._client.detach(plugin)
        return self

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._client, name)
        if not callable(attr):
            return attr
        # Auto-wrap `iter_*` generator methods into AsyncIterator helpers
        if name.startswith("iter_"):
            return self._wrap_iterator(attr)
        return self._wrap_callable(attr)

    @staticmethod
    def _wrap_callable(fn: Callable[..., Any]) -> Callable[..., Any]:
        async def _call(*args: Any, **kwargs: Any) -> Any:
            return await asyncio.to_thread(fn, *args, **kwargs)

        _call.__name__ = getattr(fn, "__name__", "async_call")
        return _call

    @staticmethod
    def _wrap_iterator(fn: Callable[..., Any]) -> Callable[..., AsyncIterator[Any]]:
        async def _aiter(*args: Any, **kwargs: Any) -> AsyncIterator[Any]:
            it = fn(*args, **kwargs)
            if not inspect.isgenerator(it) and not hasattr(it, "__next__"):
                for item in it:
                    yield item
                return
            sentinel = object()
            while True:
                item = await asyncio.to_thread(next, it, sentinel)
                if item is sentinel:
                    break
                yield item

        _aiter.__name__ = getattr(fn, "__name__", "async_iter")
        return _aiter

    async def close(self) -> None:
        await asyncio.to_thread(self._client.close)

    async def __aenter__(self) -> AsyncClient:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()
