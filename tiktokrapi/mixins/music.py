"""Music (sound) endpoints and streaming audio download."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from .. import config, exceptions
from ..endpoints import discovery as ep_discovery
from ..endpoints import users as ep_users
from ..pagination import paginate
from ..types import Music, Video
from ._base import _ClientMixinBase, exec_spec


def _video_key(item: Any) -> Any:
    return getattr(item, "id", item)


class MusicMixin(_ClientMixinBase):
    def music_detail(self, music_id: str, *, language: str = "en") -> dict[str, Any]:
        return exec_spec(
            self.http, ep_discovery.build_music_detail(music_id, language=language)
        )

    def music_info(self, music_id: str, *, language: str = "en") -> Music:
        """Fetch typed `Music` metadata for a sound ID."""
        return ep_discovery.parse_music_info(
            self.music_detail(music_id, language=language), music_id=music_id
        )

    def music_download(
        self,
        music_id: str,
        folder: str | Path = ".",
        *,
        filename: str | None = None,
        music: Music | None = None,
        overwrite: bool = True,
        progress_callback: Callable[[int, int | None], None] | None = None,
    ) -> Path:
        """Stream-download a TikTok sound/audio MP3 to `folder` and return the saved file path."""
        music = music or self.music_info(music_id)
        if not music.play_url:
            raise exceptions.InvalidResponse(f"music {music_id} has no play_url")
        out_dir = Path(folder)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = filename or music.id
        out_path = out_dir / (stem if stem.endswith(".mp3") else f"{stem}.mp3")
        if not overwrite and out_path.exists() and out_path.stat().st_size > 0:
            return out_path
        self.http.stream_to_file(
            music.play_url,
            out_path,
            headers={
                "User-Agent": self.ua,
                "Referer": config.ROOT_REFERER,
                "Accept": "*/*",
            },
            timeout=config.DEFAULT_TIMEOUT * 2,
            progress_callback=progress_callback,
        )
        return out_path

    def music_videos(
        self, music_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        data = exec_spec(
            self.http, ep_discovery.build_music_videos(music_id, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    def iter_music_videos(
        self,
        music_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over videos using a sound."""
        return paginate(
            lambda cur: self.music_videos(music_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_video_key,
        )
