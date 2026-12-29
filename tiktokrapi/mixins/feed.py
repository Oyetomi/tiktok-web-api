"""FYP, preload, related feeds, and single-video info/download."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .. import config, exceptions
from ..extractors import extract_video, extract_videos
from ..types import Video
from ..utils import extract_video_id

if TYPE_CHECKING:
    from .. import Client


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
    ) -> Path:
        """Download a TikTok video MP4 to `folder` and return the saved file path."""
        video = self.video_info(video_id_or_url)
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
