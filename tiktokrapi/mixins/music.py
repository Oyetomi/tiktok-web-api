"""Music (sound) endpoints and audio download."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from .. import config, exceptions
from ..extractors import extract_videos
from ..types import Music, Video

if TYPE_CHECKING:
    from .. import Client


class MusicMixin:
    self: Client

    def music_detail(self, music_id: str, *, language: str = "en") -> dict:
        return self.http.request(
            "/api/music/detail/",
            params={"musicId": music_id, "language": language},
            from_page="music",
        )

    def music_info(self, music_id: str, *, language: str = "en") -> Music:
        """Fetch typed `Music` metadata for a sound ID."""
        data = self.music_detail(music_id, language=language)
        raw = (data.get("musicInfo") or {}).get("music")
        if not raw:
            msg = data.get("statusMsg") or data.get("status_msg") or f"music {music_id} not found"
            raise exceptions.NotFound(str(msg))
        return Music.model_validate(raw)

    def music_download(
        self,
        music_id: str,
        folder: str | Path = ".",
        *,
        filename: str | None = None,
        music: Music | None = None,
    ) -> Path:
        """Download a TikTok sound/audio MP3 to `folder` and return the saved file path."""
        music = music or self.music_info(music_id)
        if not music.play_url:
            raise exceptions.InvalidResponse(f"music {music_id} has no play_url")
        r = self.http.session.get(
            music.play_url,
            headers={
                "User-Agent": self.ua,
                "Referer": config.ROOT_REFERER,
                "Accept": "*/*",
            },
            timeout=config.DEFAULT_TIMEOUT * 2,
        )
        if r.status_code != 200 or not r.content:
            raise exceptions.InvalidResponse(
                f"music download failed (status {r.status_code}, {len(r.content)} bytes)"
            )
        out_dir = Path(folder)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = filename or music.id
        out_path = out_dir / (stem if stem.endswith(".mp3") else f"{stem}.mp3")
        out_path.write_bytes(r.content)
        return out_path

    def music_videos(
        self, music_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        data = self.http.request(
            "/api/music/item_list/",
            params={"musicID": music_id, "count": count, "cursor": cursor},
            from_page="music",
        )
        return (
            extract_videos(data.get("itemList", [])),
            int(data.get("cursor", 0)),
            bool(data.get("hasMore", False)),
        )

    def iter_music_videos(
        self, music_id: str, *, amount: int = 0, page_size: int = 30
    ) -> Iterator[Video]:
        """Auto-paginating iterator over videos using a sound."""
        cursor = 0
        yielded = 0
        while True:
            videos, cursor, has_more = self.music_videos(music_id, count=page_size, cursor=cursor)
            if not videos:
                break
            for v in videos:
                yield v
                yielded += 1
                if amount and yielded >= amount:
                    return
            if not has_more:
                break
