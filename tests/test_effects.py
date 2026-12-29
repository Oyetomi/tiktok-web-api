"""Effects: links, details, videos, and the command. No network."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import pytest

from tiktokrapi import AsyncClient, Client, Effect
from tiktokrapi import cli as cli_module
from tiktokrapi.cli import main as cli_main
from tiktokrapi.exceptions import InvalidResponse, NotFound
from tiktokrapi.extractors import extract_video, extract_videos
from tiktokrapi.utils import extract_effect_id

ABOUT = {"statusCode": 0, "stickerInfo": {
    "sticker": {"id": "77", "name": "Glow Up!", "desc": "Shiny", "coverUrls": {"urlList": ["icon.png"]}, "stickerStats": {"useCount": 5}},
    "author": {"id": "1", "uniqueId": "ada"}}}
TOTALS = {"status_code": 0, "sticker_infos": [{"id": "77", "user_count": 500, "vv_count": 9000, "publish_time": 1566568880000}]}
UNKNOWN = {"statusCode": 10208, "status_code": 0, "status_msg": ""}


def item(n: int) -> dict[str, Any]:
    return {"aweme_id": str(n), "desc": f"v{n}", "create_time": 5, "author": {"uid": "1", "unique_id": "ada"},
            "statistics": {"play_count": 10, "digg_count": 2},
            "video": {"duration": 15021, "play_addr": {"url_list": ["v.mp4"]}}}


class TikTok:
    def __init__(self) -> None:
        self.about: Any = ABOUT
        self.totals: Any = TOTALS
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def answer(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        self.asked.append((path, params))
        if path == "/api/sticker/detail/":
            return self.about
        if path == "/api/effect/detail/":
            if isinstance(self.totals, Exception):
                raise self.totals
            return self.totals
        assert path == "/api/effect/item/list/"
        page = {0: ([1, 2], 20, 1), 20: ([2, 3], 40, 0)}[params["cursor"]]
        return {"aweme_list": [item(n) for n in page[0]], "cursor": page[1], "has_more": page[2]}


class Reply:
    status_code = 200
    url = "https://www.tiktok.com/effect/Glow-Up-77?lang=en"


class NoSigner:
    ua = "Mozilla/5.0"

    def sign(self, url: str, **_: Any) -> str:
        return url

    def close(self) -> None:
        pass


@pytest.fixture(params=["sync", "async"])
def call(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    """Call one method on `Client` and on `AsyncClient`; iterators come back as lists."""

    def run(tiktok: TikTok, method: str, *args: Any, **kwargs: Any) -> Any:
        if request.param == "sync":
            with Client(signer=NoSigner(), warmup=False) as cl:
                monkeypatch.setattr(cl.http, "execute", lambda spec: tiktok.answer(spec.path, spec.params))
                monkeypatch.setattr(cl.http, "raw_request", lambda *_, **__: Reply())
                result = getattr(cl, method)(*args, **kwargs)
                return list(result) if method.startswith("iter_") else result

        async def later() -> Any:
            async def execute(spec: Any) -> dict[str, Any]:
                return tiktok.answer(spec.path, spec.params)

            async def raw(*_: Any, **__: Any) -> Reply:
                return Reply()

            async with AsyncClient(signer=NoSigner(), warmup=False) as cl:
                monkeypatch.setattr(cl.http, "execute", execute)
                monkeypatch.setattr(cl.http, "raw_request", raw)
                result = getattr(cl, method)(*args, **kwargs)
                return [v async for v in result] if method.startswith("iter_") else await result

        return asyncio.run(later())

    return run


@pytest.mark.parametrize("link", [
    "77", " 77 ", "https://www.tiktok.com/effect/Glow-Up-77", "https://www.tiktok.com/effect/Top-10-77?lang=en",
    "https://www.tiktok.com/sticker/77", "https://m.tiktok.com/h5/share/sticker/77.html".replace(".html", ""),
    "https://www.tiktok.com/x?_d=1&share_sticker_id=77&source=h5",
])
def test_effect_links(link):
    assert extract_effect_id(link) == "77"


@pytest.mark.parametrize("link", ["", "glow up", "https://www.tiktok.com/@ada/video/77", "https://www.tiktok.com/effect/Glow-77b"])
def test_other_links_are_refused(link):
    with pytest.raises(ValueError, match="effect ID"):
        extract_effect_id(link)


def test_details_come_from_both_requests(call):
    effect = call(TikTok(), "effect_info", "77")
    assert (effect.id, effect.name, effect.desc, effect.icon_url) == ("77", "Glow Up!", "Shiny", "icon.png")
    assert (effect.video_count, effect.view_count, effect.create_time) == (500, 9000, 1566568880)
    assert effect.creator.unique_id == "ada" and effect.url == "https://www.tiktok.com/effect/Glow-Up-77"


def test_short_links_are_followed(call):
    assert call(TikTok(), "effect_info", "https://vm.tiktok.com/abc/").id == "77"


def test_missing_totals_are_not_guessed(call):
    tiktok = TikTok()
    tiktok.totals = InvalidResponse("busy")
    effect = call(tiktok, "effect_info", "77")
    assert effect.name == "Glow Up!" and effect.video_count == 0  # not the 5 from `useCount`
    tiktok.totals = {"status_code": 4, "status_msg": "Server is currently unavailable."}
    assert call(tiktok, "effect_info", "77").video_count == 0


def test_unknown_effect(call):
    tiktok = TikTok()
    tiktok.about = UNKNOWN
    with pytest.raises(NotFound, match="effect 99 not found"):
        call(tiktok, "effect_info", "99")


def test_tiktoks_own_effects_have_no_creator(call):
    tiktok = TikTok()
    tiktok.about = {"stickerInfo": {"sticker": {"id": "77", "name": "✨"}, "author": {}}}
    effect = call(tiktok, "effect_info", "77")
    assert effect.creator is None and effect.url == "https://www.tiktok.com/effect/effect-77"


def test_videos_are_paged_without_repeats(call):
    tiktok = TikTok()
    videos, cursor, more = call(tiktok, "effect_videos", "77")
    assert ([v.id for v in videos], cursor, more) == (["1", "2"], 20, True)
    assert [v.id for v in call(tiktok, "iter_effect_videos", "https://www.tiktok.com/effect/a-77")] == ["1", "2", "3"]
    assert {p["sticker_id"] for _, p in tiktok.asked} == {"77"}


def test_app_style_videos_report_seconds():
    video = extract_video(item(1))
    assert video.video.duration == 15 and video.stats.play_count == 10
    assert extract_video({"id": "1", "video": {"duration": 15}}).video.duration == 15


def test_videos_name_their_effects():
    video = extract_video({"id": "1", "effectStickers": [{"ID": "77", "name": "Glow"}, {"ID": "77", "name": "Glow"}, {"ID": "8", "name": "Hat"}, {}]})
    assert [(e.id, e.name) for e in video.effects] == [("77", "Glow"), ("8", "Hat")]
    assert extract_video({"id": "1"}).effects == []


def test_lists_do_not_guess_effects():
    shared = [{"ID": "77", "name": "Glow"}, {"ID": "8", "name": "Hat"}]  # TikTok repeats this on every video
    assert [v.effects for v in extract_videos([{"id": n, "effectStickers": shared} for n in "12"])] == [[], []]


def test_effect_command(monkeypatch, capsys):
    class FakeClient:
        effect = Effect(id="77", name="Glow\x1b Up", video_count=1_080_000_000, view_count=26_600_000_000)

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *_: Any) -> None:
            pass

        def effect_info(self, target: str) -> Effect:
            return self.effect

        def iter_effect_videos(self, effect: str, *, amount: int) -> Any:
            return iter([extract_video(item(1))])

    monkeypatch.setattr(cli_module, "_open_client", lambda args: FakeClient())
    assert not cli_main(["effect", "77"])
    out = capsys.readouterr().out
    assert "Glow Up" in out and "\x1b" not in out and "26.6B views" in out and "0:15" in out and "@ada" in out
    assert not cli_main(["effect", "77", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["effect"]["url"].endswith("-77") and data["videos"][0]["id"] == "1"
