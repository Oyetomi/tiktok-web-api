"""Shared transport helpers for synchronous and asynchronous domain services."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .. import config
from ..endpoints import RequestSpec
from ..settings import DeviceProfile


def id_key(item: Any) -> Any:
    return getattr(item, "id", item)


def cid_key(item: Any) -> Any:
    return getattr(item, "cid", item)


def room_key(item: Any) -> Any:
    return getattr(item, "room_id", item)


def exec_spec(http: Any, spec: RequestSpec) -> dict[str, Any]:
    """Execute a Sans-I/O `RequestSpec` on either a real `HttpClient` or a minimal test stub."""
    execute = getattr(http, "execute", None)
    if callable(execute):
        return execute(spec)
    kwargs: dict[str, Any] = {
        "params": spec.params,
        "from_page": spec.from_page,
    }
    if spec.method != "GET":
        kwargs["method"] = spec.method
    if spec.referer is not None:
        kwargs["referer"] = spec.referer
    if not spec.sign:
        kwargs["sign"] = False
    if spec.body is not None:
        kwargs["body"] = spec.body
    if spec.content_type is not None:
        kwargs["content_type"] = spec.content_type
    return http.request(spec.path, **kwargs)


async def async_exec_spec(http: Any, spec: RequestSpec) -> dict[str, Any]:
    """Execute a Sans-I/O `RequestSpec` on an `AsyncHttpClient` or minimal async stub."""
    execute = getattr(http, "execute", None)
    if callable(execute):
        return await execute(spec)
    kwargs: dict[str, Any] = {
        "params": spec.params,
        "from_page": spec.from_page,
    }
    if spec.method != "GET":
        kwargs["method"] = spec.method
    if spec.referer is not None:
        kwargs["referer"] = spec.referer
    if not spec.sign:
        kwargs["sign"] = False
    if spec.body is not None:
        kwargs["body"] = spec.body
    if spec.content_type is not None:
        kwargs["content_type"] = spec.content_type
    return await http.request(spec.path, **kwargs)


def resolve_ua(http: Any, get_ua: Callable[[], str | None] | None = None) -> str:
    if get_ua is not None:
        ua = get_ua()
        if ua:
            return ua
    return str(getattr(http, "ua", None) or config.UA)


def resolve_device(
    http: Any, get_device: Callable[[], DeviceProfile | None] | None = None
) -> Any:
    if get_device is not None:
        dev = get_device()
        if dev is not None:
            return dev
    return getattr(http, "device", None)


def resolve_app_language(
    http: Any, get_device: Callable[[], DeviceProfile | None] | None = None
) -> str:
    dev = resolve_device(http, get_device)
    return str(getattr(dev, "app_language", None) or "en")


def resolve_device_platform(
    http: Any, get_device: Callable[[], DeviceProfile | None] | None = None
) -> str:
    dev = resolve_device(http, get_device)
    return str(getattr(dev, "device_platform", None) or "web_pc")
