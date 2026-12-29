"""Music (sound) Client mixin delegating to `ServiceRegistry.music`."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from ..types import Music, Video
from ._base import _ClientMixinBase


class MusicMixin(_ClientMixinBase):
    def music_detail(self, music_id: str, *, language: str = "en") -> dict[str, Any]:
        return self._services().music.detail(music_id, language=language)

    def music_info(self, music_id: str, *, language: str = "en") -> Music:
        """Fetch typed `Music` metadata for a sound ID."""
        return self._services().music.info(music_id, language=language)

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
        return self._services().music.download(
            music_id,
            folder=folder,
            filename=filename,
            music=music,
            overwrite=overwrite,
            progress_callback=progress_callback,
        )

    def music_videos(
        self, music_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        return self._services().music.videos(music_id, count=count, cursor=cursor)

    def iter_music_videos(
        self,
        music_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over videos using a sound."""
        return self._services().music.iter_videos(
            music_id, amount=amount, page_size=page_size, max_pages=max_pages
        )
