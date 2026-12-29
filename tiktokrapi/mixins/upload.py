"""Video upload — streaming multi-step pipeline with caption tag extraction and chunk retries.

Reverse-engineered from makiisthenes/TiktokAutoUploader (MIT). 7 steps:

  1. POST /api/v1/web/project/create/?creation_id=<21char>&type=1&aid=1988
       → returns project_id

  2. GET /api/v1/video/upload/auth/?aid=1988
       → returns AWS SigV4 creds (vod, ap-singapore-1)

  3. GET https://www.tiktok.com/top/v1?Action=ApplyUploadInner&...&FileSize=N&s=g158iqx8434
       → AWS SigV4 signed
       → returns Vid (video_id), StoreUri, UploadHost, Auth, SessionKey

  4. POST https://<UploadHost>/<StoreUri>?partNumber=N&uploadID=<uuid>&phase=transfer
       → header Authorization: <Auth>, Content-Crc32: <crc32 hex>
       → push 5 MB chunks one by one (streamed from disk)

  5. POST https://<UploadHost>/<StoreUri>?uploadID=<uuid>&phase=finish&uploadmode=part
       → body: "1:<crc1>,2:<crc2>,..."
       → commits chunks

  6. POST https://www.tiktok.com/top/v1?Action=CommitUploadInner&Version=2020-11-19&SpaceName=tiktok
       → AWS SigV4 signed
       → body: {"SessionKey": "...", "Functions": [{"name": "GetMeta"}]}

  7. POST /tiktok/web/project/post/v1/?app_name=tiktok_web&channel=tiktok_web
        &device_platform=web&aid=1988&msToken=...&X-Bogus=...&X-Gnarly=...
       → body: post payload (creation_id, video_id, text, text_extra, privacy, ...)
"""
from __future__ import annotations

import json
import re
import secrets
import string
import time
import uuid
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import config
from ..endpoints import interact as ep_interact
from ..endpoints.interact import check_action_response
from ..exceptions import TikTokError, UploadError
from ._base import _ClientMixinBase, exec_spec

if TYPE_CHECKING:
    from ..types import User

CHUNK_SIZE = 5 * 1024 * 1024  # 5 MB
_TAG_TOKEN_RE = re.compile(r"(?:^|(?<=\s))([#@])([A-Za-z0-9_.]+)")


def _utf16_offset(text: str, py_index: int) -> int:
    """Convert Python character index to UTF-16 code unit offset (matching JS String indices)."""
    return len(text[:py_index].encode("utf-16-le")) // 2


def extract_caption_tags(
    caption: str,
    *,
    resolve_user: Callable[[str], User] | None = None,
) -> list[dict[str, Any]]:
    """Parse `#hashtags` (and `@mentions` when `resolve_user` is provided) into TikTok `text_extra` entries.

    Offsets are computed in UTF-16 code units to match JavaScript `String.length`
    even when the caption contains emojis or non-BMP characters.
    """
    entries: list[dict[str, Any]] = []
    for match in _TAG_TOKEN_RE.finditer(caption):
        prefix, token = match.group(1), match.group(2)
        start = _utf16_offset(caption, match.start(1))
        end = _utf16_offset(caption, match.end(2))
        if prefix == "#":
            clean_tag = token.rstrip(".")
            if not clean_tag:
                continue
            end = _utf16_offset(caption, match.start(1) + 1 + len(clean_tag))
            entries.append({
                "start": start,
                "end": end,
                "type": 1,
                "hashtag_name": clean_tag,
                "is_commerce": False,
            })
        elif prefix == "@" and resolve_user is not None:
            handle = token.rstrip(".")
            if not handle:
                continue
            end = _utf16_offset(caption, match.start(1) + 1 + len(handle))
            try:
                user = resolve_user(handle)
            except Exception:
                continue
            if user.id and user.sec_uid:
                entries.append({
                    "start": start,
                    "end": end,
                    "type": 0,
                    "user_id": user.id,
                    "sec_uid": user.sec_uid,
                })
    return entries


_extract_tags = extract_caption_tags


def _aws_sign_headers(aws_auth, method: str, url: str, body: bytes | str | None = None, ua: str = "") -> dict[str, str]:
    """Run requests-auth-aws-sigv4 against a fake PreparedRequest-like object, return headers.

    curl_cffi doesn't support requests.auth.AuthBase callables, so we run sigv4 manually
    and pass the resulting Authorization/x-amz-* headers via the headers= kwarg.
    """
    import requests

    pr = requests.PreparedRequest()
    pr.prepare(method=method, url=url, data=body, headers={"User-Agent": ua} if ua else None)
    aws_auth(pr)  # mutates pr.headers
    return {
        k: (v.decode("latin-1") if isinstance(v, bytes) else str(v))
        for k, v in pr.headers.items()
    }


def _random_creation_id(length: int = 21) -> str:
    chars = string.ascii_letters + string.digits + "_"
    return "".join(secrets.choice(chars) for _ in range(length))


def _crc32_hex(data: bytes) -> str:
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"


class UploadMixin(_ClientMixinBase):
    def upload(
        self,
        video_path: str | Path,
        caption: str = "",
        *,
        text_extra: list[dict] | None = None,
        auto_tags: bool = False,
        markup_text: str | None = None,
        visibility: int = 0,  # 0=public, 1=friends, 2=private
        allow_comment: bool = True,
        allow_duet: bool = True,
        allow_stitch: bool = True,
        schedule_time: int = 0,
        sound_exemption: bool = False,
        playlist_id: str = "",
        playlist_name: str = "",
        poster_delay: int = 0,
        aws_region: str = "ap-singapore-1",
        max_chunk_retries: int = 3,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> dict:
        """Stream-upload a video and publish.

        Args:
            video_path: path to .mp4 or other supported video
            caption: post text (max 2200 chars)
            text_extra: optional list of {start, end, type, hashtag_name|user_id, ...}
                        for hashtags/mentions. Use `extract_caption_tags(caption)` or set `auto_tags=True`.
            auto_tags: when True and `text_extra` is None, automatically extract `#hashtags`
                       and `@mentions` from `caption`.
            visibility: 0=public, 1=friends, 2=private
            schedule_time: unix-relative seconds to schedule (900-864000), 0=publish now
            poster_delay: cover-frame timestamp offset in milliseconds
            aws_region: AWS SigV4 region for TikTok VOD upload (default `ap-singapore-1`)
            max_chunk_retries: retries per 5 MB chunk on transient network/5xx failure
            progress_callback: optional `callback(bytes_uploaded, total_bytes)`

        Returns:
            Server response JSON.
        """
        from requests_auth_aws_sigv4 import AWSSigV4

        path = Path(video_path)
        if not path.exists():
            raise UploadError(f"video not found: {path}")
        file_size = path.stat().st_size
        if file_size <= 0:
            raise UploadError(f"video file is empty: {path}")
        if len(caption) > 2200:
            raise UploadError("caption max 2200 chars")
        if schedule_time and (schedule_time > 864_000 or schedule_time < 900):
            raise UploadError("schedule_time must be 900-864000 (15min-10days)")
        if schedule_time and visibility == 2:
            raise UploadError("scheduled posts cannot be private")

        resolved_text_extra = text_extra
        if resolved_text_extra is None and auto_tags and caption:
            resolved_text_extra = extract_caption_tags(
                caption,
                resolve_user=lambda handle: self.user_detail(unique_id=handle),
            )

        # Step 0: warm up via tiktokstudio/upload — mints upload-scope msToken
        self.http.raw_request(
            "GET",
            "https://www.tiktok.com/tiktokstudio/upload",
            headers={"User-Agent": self.ua, "Accept": "text/html"},
            timeout=config.DEFAULT_TIMEOUT,
        )
        self.http.raw_request(
            "GET",
            "https://www.tiktok.com/tiktokstudio",
            headers={"User-Agent": self.ua, "Accept": "text/html"},
            timeout=config.DEFAULT_TIMEOUT,
        )

        # Step 1: create project (unsigned — TikTok web bundle doesn't sign this)
        creation_id = _random_creation_id()
        proj_url = (
            f"{config.API_BASE}/api/v1/web/project/create/"
            f"?creation_id={creation_id}&type=1&aid=1988"
        )
        pr = self.http.raw_request(
            "POST",
            proj_url,
            headers={
                "User-Agent": self.ua,
                "Referer": "https://www.tiktok.com/tiktokstudio/upload",
                "Accept": "application/json",
            },
            timeout=config.DEFAULT_TIMEOUT,
            repeatable=True,
        )
        try:
            proj = pr.json()
        except Exception as e:
            raise UploadError(f"project create non-JSON: {pr.status_code} {pr.text[:200]}") from e
        if "project" not in proj or "project_id" not in proj["project"]:
            raise UploadError(f"project create failed: {proj}")

        # Step 2: get upload auth (AWS SigV4 creds)
        auth_resp = self.http.request(
            "/api/v1/video/upload/auth/",
            params={},
            from_page="upload",
        )
        if "video_token_v5" not in auth_resp:
            raise UploadError(f"upload auth failed: {auth_resp}")
        token = auth_resp["video_token_v5"]
        aws_auth = AWSSigV4(
            "vod",
            region=aws_region,
            aws_access_key_id=token["access_key_id"],
            aws_secret_access_key=token["secret_acess_key"],  # typo is in TikTok's API
            aws_session_token=token["session_token"],
        )

        # Step 3: ApplyUploadInner — get TOS upload host + video ID
        apply_url = (
            f"https://www.tiktok.com/top/v1"
            f"?Action=ApplyUploadInner&Version=2020-11-19&SpaceName=tiktok"
            f"&FileType=video&IsInner=1&FileSize={file_size}&s=g158iqx8434"
        )
        signed_headers = _aws_sign_headers(aws_auth, "GET", apply_url, ua=self.ua)
        r = self.http.raw_request(
            "GET",
            apply_url,
            headers=signed_headers,
            timeout=config.DEFAULT_TIMEOUT,
        )
        if r.status_code != 200:
            raise UploadError(f"ApplyUploadInner failed: {r.status_code} {r.text[:200]}")
        node = r.json()["Result"]["InnerUploadAddress"]["UploadNodes"][0]
        video_id = node["Vid"]
        store_uri = node["StoreInfos"][0]["StoreUri"]
        video_auth = node["StoreInfos"][0]["Auth"]
        upload_host = node["UploadHost"]
        session_key = node["SessionKey"]

        # Step 4: stream-upload chunks from disk with per-chunk retries
        crcs: list[str] = []
        upload_id = str(uuid.uuid4())
        uploaded_bytes = 0
        part_n = 0
        chunk_attempts = max(1, int(max_chunk_retries))

        with path.open("rb") as fh:
            while True:
                chunk = fh.read(CHUNK_SIZE)
                if not chunk:
                    break
                part_n += 1
                crc = _crc32_hex(chunk)
                crcs.append(crc)
                chunk_url = (
                    f"https://{upload_host}/{store_uri}"
                    f"?partNumber={part_n}&uploadID={upload_id}&phase=transfer"
                )
                chunk_headers = {
                    "Authorization": video_auth,
                    "Content-Type": "application/octet-stream",
                    "Content-Disposition": 'attachment; filename="undefined"',
                    "Content-Crc32": crc,
                    "User-Agent": self.ua,
                }
                last_err = ""
                for attempt in range(chunk_attempts):
                    try:
                        cr = self.http.raw_request(
                            "POST",
                            chunk_url,
                            data=chunk,
                            headers=chunk_headers,
                            timeout=120,
                            ingest_cookies=False,
                            retry_transient=False,
                        )
                        if cr.status_code == 200:
                            last_err = ""
                            break
                        last_err = f"status {cr.status_code} {cr.text[:200]}"
                    except TikTokError as exc:
                        last_err = str(exc)
                    if attempt < chunk_attempts - 1:
                        time.sleep(min(8.0, 1.0 * (2 ** attempt)))
                if last_err:
                    raise UploadError(f"chunk {part_n} failed: {last_err}")
                uploaded_bytes += len(chunk)
                if progress_callback is not None:
                    progress_callback(uploaded_bytes, file_size)

        # Step 5: finish upload
        finish_url = (
            f"https://{upload_host}/{store_uri}"
            f"?uploadID={upload_id}&phase=finish&uploadmode=part"
        )
        finish_data = ",".join(f"{i + 1}:{crcs[i]}" for i in range(len(crcs)))
        fr = self.http.raw_request(
            "POST",
            finish_url,
            data=finish_data,
            headers={
                "Authorization": video_auth,
                "Content-Type": "text/plain;charset=UTF-8",
                "User-Agent": self.ua,
            },
            timeout=config.DEFAULT_TIMEOUT,
            ingest_cookies=False,
            repeatable=True,
        )
        if fr.status_code != 200:
            raise UploadError(f"finish failed: {fr.status_code} {fr.text[:200]}")

        # Step 6: CommitUploadInner
        commit_url = (
            "https://www.tiktok.com/top/v1"
            "?Action=CommitUploadInner&Version=2020-11-19&SpaceName=tiktok"
        )
        commit_body = json.dumps(
            {"SessionKey": session_key, "Functions": [{"name": "GetMeta"}]}
        )
        commit_headers = _aws_sign_headers(aws_auth, "POST", commit_url, body=commit_body, ua=self.ua)
        commit_headers["Content-Type"] = "text/plain"
        cr = self.http.raw_request(
            "POST",
            commit_url,
            data=commit_body,
            headers=commit_headers,
            timeout=config.DEFAULT_TIMEOUT,
            repeatable=True,
        )
        if cr.status_code != 200:
            raise UploadError(f"CommitUploadInner failed: {cr.status_code} {cr.text[:200]}")

        # Step 7: publish
        post_payload = self._build_post_payload(
            creation_id=creation_id,
            video_id=video_id,
            text=caption,
            text_extra=resolved_text_extra or [],
            markup_text=markup_text or caption,
            visibility=visibility,
            allow_comment=int(allow_comment),
            allow_duet=int(allow_duet),
            allow_stitch=int(allow_stitch),
            schedule_time=schedule_time,
            sound_exemption=int(sound_exemption),
            playlist_id=playlist_id,
            playlist_name=playlist_name,
            poster_delay=int(poster_delay),
        )
        return self._publish_post(post_payload)

    def _build_post_payload(
        self,
        *,
        creation_id: str,
        video_id: str,
        text: str,
        text_extra: list[dict],
        markup_text: str,
        visibility: int,
        allow_comment: int,
        allow_duet: int,
        allow_stitch: int,
        schedule_time: int,
        sound_exemption: int,
        playlist_id: str,
        playlist_name: str,
        poster_delay: int = 0,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "post_common_info": {
                "creation_id": creation_id,
                "enter_post_page_from": 1,
                "post_type": 3,
            },
            "feature_common_info_list": [
                {
                    "geofencing_regions": [],
                    "playlist_name": playlist_name,
                    "playlist_id": playlist_id,
                    "tcm_params": '{"commerce_toggle_info":{}}',
                    "sound_exemption": sound_exemption,
                    "anchors": [],
                    "vedit_common_info": {"draft": "", "video_id": video_id},
                    "privacy_setting_info": {
                        "visibility_type": visibility,
                        "allow_duet": allow_duet,
                        "allow_stitch": allow_stitch,
                        "allow_comment": allow_comment,
                    },
                }
            ],
            "single_post_req_list": [
                {
                    "batch_index": 0,
                    "video_id": video_id,
                    "is_long_video": 0,
                    "single_post_feature_info": {
                        "text": text,
                        "text_extra": text_extra,
                        "markup_text": markup_text,
                        "music_info": {},
                        "poster_delay": poster_delay,
                    },
                }
            ],
        }
        if schedule_time > 0:
            payload["feature_common_info_list"][0]["schedule_time"] = (
                schedule_time + int(time.time())
            )
        return payload

    def _publish_post(self, body: dict[str, Any]) -> dict:
        """POST tiktok/web/project/post/v1/ with minimal query + signed URL."""
        ms = self.http.ms_token
        base = (
            "https://www.tiktok.com/tiktok/web/project/post/v1/"
            f"?app_name=tiktok_web&channel=tiktok_web&device_platform=web&aid=1988&msToken={ms}"
        )
        signed = self.signer.sign(base)
        body_str = json.dumps(body)
        r = self.http.raw_request(
            "POST",
            signed,
            data=body_str,
            headers={
                "User-Agent": self.ua,
                "Content-Type": "application/json",
                "Referer": "https://www.tiktok.com/tiktokstudio/upload",
            },
            timeout=config.DEFAULT_TIMEOUT,
        )
        if r.status_code != 200:
            raise UploadError(f"publish failed: {r.status_code} {r.text[:300]}")
        try:
            data = r.json()
        except Exception as e:
            raise UploadError(f"publish JSON parse failed: {e}") from e
        if data.get("status_code") != 0:
            raise UploadError(f"publish rejected: {data}")
        return data

    def _resolve_upload_video_id(self, aweme_id_or_url: str) -> str:
        s = str(aweme_id_or_url).strip()
        if s.isdigit():
            return s
        resolver = getattr(self, "resolve_video_id", None)
        if callable(resolver):
            return str(resolver(s))
        return s

    def delete_video(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        """Delete one of the user's own videos (accepts ID or URL)."""
        video_id = self._resolve_upload_video_id(aweme_id)
        data = exec_spec(self.http, ep_interact.build_delete_video(video_id))
        if check:
            check_action_response(data, action="delete_video")
        return data

    def visibility(
        self, aweme_id: str, *, visibility: int, check: bool = False
    ) -> dict[str, Any]:
        """Change video visibility (0=public, 1=friends, 2=private). Accepts ID or URL."""
        video_id = self._resolve_upload_video_id(aweme_id)
        data = exec_spec(
            self.http, ep_interact.build_modify_visibility(video_id, visibility=visibility)
        )
        if check:
            check_action_response(data, action="visibility")
        return data
