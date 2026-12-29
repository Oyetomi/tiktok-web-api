"""FYP, preload, related feeds, and single-video info/streaming download."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from .. import config, exceptions
from ..endpoints import discovery as ep_discovery
from ..endpoints import feeds as ep_feeds
from ..endpoints import hydration as ep_hydration
from ..endpoints.feeds import parse_webvtt_transcript
from ..types import ExploreCategory, Video
from ..utils import extract_video_id
from ._base import _ClientMixinBase, exec_spec

__all__ = ["FeedMixin", "parse_webvtt_transcript"]


class FeedMixin(_ClientMixinBase):
    def fyp(self, *, count: int = 6) -> list[Video]:
        """For You Page feed."""
        return ep_feeds.parse_video_list(exec_spec(self.http, ep_feeds.build_fyp(count=count)))

    def preload(self, *, count: int = 3) -> list[Video]:
        return ep_feeds.parse_video_list(exec_spec(self.http, ep_feeds.build_preload(count=count)))

    def following_feed(self, *, count: int = 12) -> list[Video]:
        """Following tab feed (requires login)."""
        return ep_feeds.parse_video_list(
            exec_spec(self.http, ep_feeds.build_following_feed(count=count))
        )

    def explore_categories(self) -> list[ExploreCategory]:
        """List TikTok Explore categories via `/api/explore/category_list/`."""
        return ep_discovery.parse_explore_categories(
            exec_spec(self.http, ep_discovery.build_explore_categories())
        )

    def explore(
        self, category_type: int | str = 120, *, count: int = 16
    ) -> tuple[list[Video], bool]:
        """Fetch Explore feed videos by numeric category type (default `120` = All) or name."""
        cat_id: int
        if isinstance(category_type, str) and not category_type.strip().isdigit():
            needle = category_type.strip().lower()
            match = next((c for c in self.explore_categories() if needle in c.name.lower()), None)
            if match is None:
                raise exceptions.NotFound(f"explore category {category_type!r} not found")
            cat_id = match.type
        else:
            cat_id = int(category_type)
        return ep_discovery.parse_explore_videos(
            exec_spec(self.http, ep_discovery.build_explore_videos(category_type=cat_id, count=count))
        )

    def resolve_video_id(self, video_id_or_url: str) -> str:
        """Resolve numeric ID, full TikTok URL, or short link (`vm.tiktok.com` / `vt.tiktok.com` / `/t/`)."""
        s = str(video_id_or_url).strip()
        try:
            return extract_video_id(s)
        except ValueError:
            pass
        if s.startswith(("http://", "https://")) and "tiktok.com" in s.lower():
            r = self.http.raw_request(
                "GET",
                s,
                headers={"User-Agent": self.ua, "Accept": "text/html"},
                allow_redirects=True,
                timeout=config.DEFAULT_TIMEOUT,
            )
            return extract_video_id(str(r.url))
        raise ValueError(f"Could not extract TikTok video ID from: {video_id_or_url!r}")

    def related(self, aweme_id: str, *, count: int = 16) -> list[Video]:
        video_id = self.resolve_video_id(aweme_id)
        return ep_feeds.parse_video_list(
            exec_spec(self.http, ep_feeds.build_related(video_id, count=count))
        )

    def video_info(self, video_id_or_url: str) -> Video:
        """Fetch full video metadata by numeric ID, full URL, or short link (with HTML fallback)."""
        video_id = self.resolve_video_id(video_id_or_url)
        try:
            data = exec_spec(self.http, ep_feeds.build_video_info(video_id))
            return ep_feeds.parse_video_info(data, video_id=video_id)
        except (exceptions.InvalidResponse, exceptions.SignatureError, exceptions.RateLimited) as api_err:
            if not hasattr(self.http, "raw_request"):
                raise
            try:
                r = self.http.raw_request(
                    "GET",
                    ep_hydration.video_page_html_url(video_id),
                    headers={"User-Agent": self.ua, "Accept": "text/html"},
                    allow_redirects=True,
                    timeout=config.DEFAULT_TIMEOUT,
                )
                return ep_hydration.parse_video_info_html(r.text, video_id=video_id)
            except (exceptions.NotFound, exceptions.PrivateAccount):
                raise
            except Exception:
                raise api_err from None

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
        video = video or self.video_info(video_id_or_url)
        out_dir = Path(folder)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = filename or video.id
        out_path = out_dir / (stem if stem.endswith(".mp4") else f"{stem}.mp4")
        if not overwrite and out_path.exists() and out_path.stat().st_size > 0:
            return out_path

        candidates = ep_feeds.select_video_download_urls(video)
        last_err = "no candidates tried"
        headers = {
            "User-Agent": self.ua,
            "Referer": config.ROOT_REFERER,
            "Accept": "*/*",
        }
        for url in candidates:
            try:
                self.http.stream_to_file(
                    url,
                    out_path,
                    headers=headers,
                    timeout=config.DEFAULT_TIMEOUT * 3,
                    progress_callback=progress_callback,
                    validator=lambda head: b"ftyp" in head[:64],
                )
                return out_path
            except exceptions.TikTokError as exc:
                last_err = str(exc)

        raise exceptions.InvalidResponse(f"video download failed ({last_err})")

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
        video = video or self.video_info(video_id_or_url)
        if not video.images:
            raise exceptions.InvalidResponse(f"post {video.id} is not a photo carousel (0 images)")
        out_dir = Path(folder) / video.id
        out_dir.mkdir(parents=True, exist_ok=True)
        saved: list[Path] = []
        headers = {
            "User-Agent": self.ua,
            "Referer": config.ROOT_REFERER,
            "Accept": "image/*,*/*",
        }
        for idx, img_url in enumerate(video.images, 1):
            r = self.http.raw_request(
                "GET",
                img_url,
                headers=headers,
                timeout=config.DEFAULT_TIMEOUT * 2,
                ingest_cookies=False,
            )
            if r.status_code != 200 or not r.content:
                raise exceptions.InvalidResponse(
                    f"photo slide {idx} download failed (status {r.status_code})"
                )
            ct = (r.headers.get("content-type") or "").lower()
            ext = ".webp" if "webp" in ct else (".png" if "png" in ct else ".jpg")
            p = out_dir / f"{idx:02d}{ext}"
            if overwrite or not p.exists() or p.stat().st_size == 0:
                p.write_bytes(r.content)
            saved.append(p)
        if include_audio and video.music and (
            video.music.play_url or (video.music.id and video.music.id != "0")
        ):
            saved.append(
                self.music_download(
                    video.music.id,
                    folder=out_dir,
                    filename="audio.mp3",
                    music=video.music if video.music.play_url else None,
                    overwrite=overwrite,
                )
            )
        return saved

    def video_subtitles(
        self,
        video_id_or_url: str,
        *,
        language: str | None = None,
        video: Video | None = None,
    ) -> tuple[str, str]:
        """Fetch raw WebVTT subtitles for a video. Returns `(language_code, webvtt_text)`."""
        video = video or self.video_info(video_id_or_url)
        chosen = ep_feeds.select_subtitle(video, language=language)
        r = self.http.raw_request(
            "GET",
            chosen.url,
            headers={"User-Agent": self.ua, "Referer": config.ROOT_REFERER},
            timeout=config.DEFAULT_TIMEOUT,
            ingest_cookies=False,
        )
        if r.status_code != 200 or not r.text:
            raise exceptions.InvalidResponse(f"subtitle download failed (status {r.status_code})")
        return chosen.language, r.text

    def video_transcript(
        self,
        video_id_or_url: str,
        *,
        language: str | None = None,
    ) -> str:
        """Fetch clean plain-text transcript (WebVTT timestamps stripped) for a video."""
        _, vtt = self.video_subtitles(video_id_or_url, language=language)
        return parse_webvtt_transcript(vtt)
