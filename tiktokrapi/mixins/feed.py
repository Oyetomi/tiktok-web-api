"""FYP, explore, related feeds, and single-video info/download mixin delegating to `ServiceRegistry.feeds`."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..endpoints.feeds import parse_webvtt_transcript
from ..types import ExploreCategory, Video
from ._base import _ClientMixinBase

__all__ = ["FeedMixin", "parse_webvtt_transcript"]


class FeedMixin(_ClientMixinBase):
    def fyp(self, *, count: int = 6) -> list[Video]:
        """For You Page feed."""
        return self._services().feeds.fyp(count=count)

    def preload(self, *, count: int = 3) -> list[Video]:
        return self._services().feeds.preload(count=count)

    def following_feed(self, *, count: int = 12) -> list[Video]:
        """Following tab feed (requires login)."""
        return self._services().feeds.following_feed(count=count)

    def explore_categories(self) -> list[ExploreCategory]:
        """List TikTok Explore categories via `/api/explore/category_list/`."""
        return self._services().feeds.explore_categories()

    def explore(
        self, category_type: int | str = 120, *, count: int = 16
    ) -> tuple[list[Video], bool]:
        """Fetch Explore feed videos by numeric category type (default `120` = All) or name."""
        return self._services().feeds.explore(category_type, count=count)

    def resolve_video_id(self, video_id_or_url: str) -> str:
        """Resolve numeric ID, full TikTok URL, or short link (`vm.tiktok.com` / `vt.tiktok.com` / `/t/`)."""
        return self._services().feeds.resolve_video_id(video_id_or_url)

    def related(self, aweme_id: str, *, count: int = 16) -> list[Video]:
        return self._services().feeds.related(aweme_id, count=count)

    def video_info(self, video_id_or_url: str) -> Video:
        """Fetch full video metadata by numeric ID, full URL, or short link (with HTML fallback)."""
        return self._services().feeds.video_info(video_id_or_url)

    def video_download(
        self,
        video_id_or_url: str,
        folder: str | Path = ".",
        *,
        filename: str | None = None,
        video: Video | None = None,
        overwrite: bool = True,
        progress_callback: Callable[[int, int | None], None] | None = None,
    ) -> Path:
        """Stream-download a TikTok video MP4 to `folder` and return the saved file path."""
        return self._services().feeds.video_download(
            video_id_or_url,
            folder=folder,
            filename=filename,
            video=video,
            overwrite=overwrite,
            progress_callback=progress_callback,
        )

    def video_download_by_url(
        self,
        url: str,
        folder: str | Path = ".",
        *,
        filename: str | None = None,
        overwrite: bool = True,
        progress_callback: Callable[[int, int | None], None] | None = None,
    ) -> Path:
        """instagrapi-style alias for `video_download(url, folder)`."""
        return self.video_download(
            url,
            folder=folder,
            filename=filename,
            overwrite=overwrite,
            progress_callback=progress_callback,
        )

    def photo_download(
        self,
        video_id_or_url: str,
        folder: str | Path = ".",
        *,
        include_audio: bool = False,
        video: Video | None = None,
        overwrite: bool = True,
    ) -> list[Path]:
        """Download all slides of a TikTok photo-carousel post (and optionally its audio MP3).

        Returns the list of saved file paths in slide order.
        """
        return self._services().feeds.photo_download(
            video_id_or_url,
            folder=folder,
            include_audio=include_audio,
            video=video,
            overwrite=overwrite,
        )

    def video_subtitles(
        self,
        video_id_or_url: str,
        *,
        language: str | None = None,
        video: Video | None = None,
    ) -> tuple[str, str]:
        """Fetch raw WebVTT subtitles for a video. Returns `(language_code, webvtt_text)`."""
        return self._services().feeds.subtitles(
            video_id_or_url, language=language, video=video
        )

    def video_transcript(
        self,
        video_id_or_url: str,
        *,
        language: str | None = None,
    ) -> str:
        """Fetch clean plain-text transcript (WebVTT timestamps stripped) for a video."""
        return self._services().feeds.transcript(video_id_or_url, language=language)
