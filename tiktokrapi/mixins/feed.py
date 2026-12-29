"""FYP, preload, related feeds, and single-video info/download."""
from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from .. import config, exceptions
from ..extractors import extract_video, extract_videos
from ..types import Video
from ..utils import extract_video_id

if TYPE_CHECKING:
    from .. import Client

_VTT_TIME_RE = re.compile(r"^\d{2}:\d{2}:\d{2}\.\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}\.\d{3}")


def parse_webvtt_transcript(vtt: str) -> str:
    """Strip WebVTT headers, cue numbers, and timestamps into clean plain-text transcript."""
    lines: list[str] = []
    for raw_line in vtt.splitlines():
        ln = raw_line.strip()
        if not ln or ln.upper().startswith("WEBVTT") or _VTT_TIME_RE.match(ln) or ln.isdigit():
            continue
        if not lines or lines[-1] != ln:
            lines.append(ln)
    return " ".join(lines)


class FeedMixin:
    self: Client

    def fyp(self, *, count: int = 6) -> list[Video]:
        """For You Page feed."""
        params = {
            "count": count,
            "coverFormat": 2,
            "isNonPersonalized": "false",
            "pullType": 1,
            "vv_count": 0,
            "vv_count_fyp": 0,
            "video_encoding": "dash",
            "showAds": "true",
            "showAboutThisAd": "true",
        }
        data = self.http.request("/api/recommend/item_list/", params=params, from_page="fyp")
        return extract_videos(data.get("itemList", []))

    def preload(self, *, count: int = 3) -> list[Video]:
        params = {"count": count, "coverFormat": 2, "video_encoding": "dash"}
        data = self.http.request("/api/preload/item_list/", params=params, from_page="fyp")
        return extract_videos(data.get("itemList", []))

    def following_feed(self, *, count: int = 12) -> list[Video]:
        """Following tab feed (requires login)."""
        data = self.http.request(
            "/api/follow/feed/",
            params={"count": count, "coverFormat": 2},
            from_page="following",
        )
        return extract_videos(data.get("itemList") or [])

    def resolve_video_id(self, video_id_or_url: str) -> str:
        """Resolve numeric ID, full TikTok URL, or short link (`vm.tiktok.com` / `vt.tiktok.com` / `/t/`)."""
        s = str(video_id_or_url).strip()
        try:
            return extract_video_id(s)
        except ValueError:
            pass
        if s.startswith(("http://", "https://")) and "tiktok.com" in s.lower():
            r = self.http.session.get(
                s,
                headers={"User-Agent": self.ua, "Accept": "text/html"},
                allow_redirects=True,
                timeout=config.DEFAULT_TIMEOUT,
            )
            return extract_video_id(str(r.url))
        raise ValueError(f"Could not extract TikTok video ID from: {video_id_or_url!r}")

    def related(self, aweme_id: str, *, count: int = 16) -> list[Video]:
        video_id = self.resolve_video_id(aweme_id)
        params = {"itemID": video_id, "count": count, "coverFormat": 2}
        data = self.http.request("/api/related/item_list/", params=params, from_page="video")
        return extract_videos(data.get("itemList", []))

    def video_info(self, video_id_or_url: str) -> Video:
        """Fetch full video metadata by numeric ID, full URL, or `vm.tiktok.com` short link."""
        video_id = self.resolve_video_id(video_id_or_url)
        data = self.http.request(
            "/api/item/detail/",
            params={"itemId": video_id},
            from_page="video",
        )
        item = (data.get("itemInfo") or {}).get("itemStruct")
        if not item:
            msg = data.get("statusMsg") or data.get("status_msg") or f"video {video_id} not found"
            raise exceptions.NotFound(str(msg))
        return extract_video(item)

    def video_download(
        self,
        video_id_or_url: str,
        folder: str | Path = ".",
        *,
        filename: str | None = None,
        video: Video | None = None,
    ) -> Path:
        """Download a TikTok video MP4 to `folder` and return the saved file path."""
        video = video or self.video_info(video_id_or_url)
        candidates: list[str] = []
        if video.video:
            for u in video.video.play_urls:
                if u and u not in candidates:
                    candidates.append(u)
            for u in (video.video.play_addr, video.video.download_addr):
                if u and u not in candidates:
                    candidates.append(u)
        if not candidates:
            raise exceptions.InvalidResponse(f"video {video.id} has no downloadable video URLs")

        # Prefer www.tiktok.com/aweme/v1/play/ URLs first as they work without prime CDN tokens
        candidates.sort(key=lambda u: 0 if "/aweme/v1/play/" in u else 1)

        last_err = "no candidates tried"
        content: bytes | None = None
        for url in candidates:
            r = self.http.session.get(
                url,
                headers={
                    "User-Agent": self.ua,
                    "Referer": config.ROOT_REFERER,
                    "Accept": "*/*",
                },
                timeout=config.DEFAULT_TIMEOUT * 3,
            )
            if r.status_code == 200 and r.content and b"ftyp" in r.content[:64]:
                content = r.content
                break
            last_err = f"status {r.status_code}, {len(r.content)} bytes from {url[:60]}"

        if content is None:
            raise exceptions.InvalidResponse(f"video download failed ({last_err})")

        out_dir = Path(folder)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = filename or video.id
        out_path = out_dir / (stem if stem.endswith(".mp4") else f"{stem}.mp4")
        out_path.write_bytes(content)
        return out_path

    def video_download_by_url(
        self, url: str, folder: str | Path = ".", *, filename: str | None = None
    ) -> Path:
        """instagrapi-style alias for `video_download(url, folder)`."""
        return self.video_download(url, folder=folder, filename=filename)

    def photo_download(
        self,
        video_id_or_url: str,
        folder: str | Path = ".",
        *,
        include_audio: bool = False,
        video: Video | None = None,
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
        for idx, img_url in enumerate(video.images, 1):
            r = self.http.session.get(
                img_url,
                headers={
                    "User-Agent": self.ua,
                    "Referer": config.ROOT_REFERER,
                    "Accept": "image/*,*/*",
                },
                timeout=config.DEFAULT_TIMEOUT * 2,
            )
            if r.status_code != 200 or not r.content:
                raise exceptions.InvalidResponse(
                    f"photo slide {idx} download failed (status {r.status_code})"
                )
            ct = (r.headers.get("content-type") or "").lower()
            ext = ".webp" if "webp" in ct else (".png" if "png" in ct else ".jpg")
            p = out_dir / f"{idx:02d}{ext}"
            p.write_bytes(r.content)
            saved.append(p)
        if include_audio and video.music and (video.music.play_url or (video.music.id and video.music.id != "0")):
            saved.append(
                self.music_download(
                    video.music.id,
                    folder=out_dir,
                    filename="audio.mp3",
                    music=video.music if video.music.play_url else None,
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
        subs = video.video.subtitles if video.video else []
        if not subs:
            raise exceptions.NotFound(f"video {video.id} has no subtitles")
        chosen = subs[0]
        if language:
            lang_low = language.lower()
            for s in subs:
                if s.language.lower().startswith(lang_low):
                    chosen = s
                    break
        r = self.http.session.get(
            chosen.url,
            headers={"User-Agent": self.ua, "Referer": config.ROOT_REFERER},
            timeout=config.DEFAULT_TIMEOUT,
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
