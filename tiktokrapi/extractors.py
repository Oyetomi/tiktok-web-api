"""Raw JSON → typed model adapters."""
from __future__ import annotations

import json
import re
from typing import Any

from .types import (
    Collection,
    Comment,
    Effect,
    ExploreCategory,
    Hashtag,
    HashtagDetail,
    HashtagStats,
    LiveGift,
    LiveRoom,
    Music,
    Playlist,
    SearchSuggestion,
    SubtitleInfo,
    User,
    UserStats,
    Video,
    VideoMeta,
    VideoStats,
)

_HYDRATION_RE = re.compile(
    r'<script\s+id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', re.S
)


def _extract_avatar_url(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        urls = value.get("url_list") or value.get("urlList")
        if isinstance(urls, list) and urls and isinstance(urls[0], str):
            return urls[0]
        return None
    return None


def _merge_stats_dicts(primary: Any, secondary: Any) -> dict[str, Any] | None:
    """Merge `stats` and `statsV2` (preferring non-empty values from V2 when present)."""
    merged: dict[str, Any] = {}
    if isinstance(primary, dict):
        merged.update(primary)
    if isinstance(secondary, dict):
        for k, v in secondary.items():
            if v is not None and v != "":
                merged[k] = v
    return merged or None


def extract_user(data: dict[str, Any]) -> User:
    # Handles /api/user/detail/, inline-author, /api/search/user/full/, and /api/comment/list/ shapes
    if not isinstance(data, dict):
        return User.model_validate({})
    nested_user = data.get("user")
    user_dict: dict[str, Any] = nested_user if isinstance(nested_user, dict) else data
    stats_dict = _merge_stats_dicts(data.get("stats"), data.get("statsV2"))
    payload: dict[str, Any] = {**user_dict}
    if "id" not in payload and "uid" in payload:
        payload["id"] = str(payload["uid"])
    bio_link_obj = payload.get("bioLink")
    if isinstance(bio_link_obj, dict) and isinstance(bio_link_obj.get("link"), str):
        payload["bio_link"] = bio_link_obj["link"]
    for key in (
        "avatar_thumb",
        "avatarThumb",
        "avatar_medium",
        "avatarMedium",
        "avatar_larger",
        "avatarLarger",
    ):
        if key in payload and not isinstance(payload[key], str):
            payload[key] = _extract_avatar_url(payload[key])
    if stats_dict:
        payload["stats"] = UserStats.model_validate(stats_dict)
    elif any(k in payload for k in ("follower_count", "following_count", "total_favorited", "aweme_count")):
        payload["stats"] = UserStats.model_validate({
            "follower_count": payload.get("follower_count"),
            "following_count": payload.get("following_count"),
            "heart_count": payload.get("total_favorited"),
            "video_count": payload.get("aweme_count"),
        })
    return User.model_validate(payload)


def _first_url(value: Any) -> str | None:
    if isinstance(value, str):
        return value or None
    if isinstance(value, dict):
        urls = value.get("url_list") or value.get("urlList") or value.get("UrlList")
        if isinstance(urls, list):
            for u in urls:
                if isinstance(u, str) and u:
                    return u
    return None


def extract_video(data: dict[str, Any]) -> Video:
    """Normalize both TikTok web (`itemList[]`) and mobile/upvote (`aweme_list[]`) item dicts."""
    if not isinstance(data, dict):
        return Video.model_validate({})
    payload = dict(data)
    if "id" not in payload and "aweme_id" in payload:
        payload["id"] = str(payload["aweme_id"])
    if "createTime" not in payload and "create_time" in payload:
        payload["createTime"] = payload["create_time"]

    author_raw = data.get("author")
    payload["author"] = (
        extract_user(author_raw) if isinstance(author_raw, dict) else User.model_validate({})
    )

    music_raw = data.get("music")
    if isinstance(music_raw, dict):
        mdict = dict(music_raw)
        if "id" not in mdict and "id_str" in mdict:
            mdict["id"] = mdict["id_str"]
        if "authorName" not in mdict and "author_name" not in mdict and isinstance(mdict.get("author"), str):
            mdict["authorName"] = mdict["author"]
        for mkey, target_key in (
            ("play_url", "playUrl"),
            ("cover_thumb", "coverThumb"),
            ("cover_medium", "coverMedium"),
            ("cover_large", "coverLarge"),
        ):
            if target_key not in mdict and mkey in mdict:
                mdict[target_key] = _first_url(mdict[mkey])
            elif target_key in mdict and not isinstance(mdict[target_key], str):
                mdict[target_key] = _first_url(mdict[target_key])
        payload["music"] = Music.model_validate(mdict)
    else:
        payload["music"] = None

    video_raw = data.get("video")
    if isinstance(video_raw, dict):
        vdict = dict(video_raw)
        urls: list[str] = []
        for bi in vdict.get("bitrateInfo") or vdict.get("bit_rate") or []:
            if isinstance(bi, dict):
                play_obj = bi.get("PlayAddr") or bi.get("play_addr") or {}
                if isinstance(play_obj, dict):
                    for u in play_obj.get("UrlList") or play_obj.get("url_list") or []:
                        if isinstance(u, str) and u and u not in urls:
                            urls.append(u)
        for key in ("playAddr", "downloadAddr", "play_addr", "download_addr"):
            val = vdict.get(key)
            if isinstance(val, str) and val and val not in urls:
                urls.append(val)
            elif isinstance(val, dict):
                for u in val.get("url_list") or val.get("UrlList") or []:
                    if isinstance(u, str) and u and u not in urls:
                        urls.append(u)
        for src_k, dst_k in (
            ("play_addr", "playAddr"),
            ("download_addr", "downloadAddr"),
            ("cover", "cover"),
            ("origin_cover", "originCover"),
            ("dynamic_cover", "dynamicCover"),
        ):
            if dst_k not in vdict and src_k in vdict:
                vdict[dst_k] = _first_url(vdict[src_k])
            elif dst_k in vdict and not isinstance(vdict[dst_k], str):
                vdict[dst_k] = _first_url(vdict[dst_k])
        if "aweme_id" in data and "play_addr" in vdict:  # app-style items count in milliseconds
            vdict["duration"] = round(int(vdict.get("duration") or 0) / 1000)
        vdict["play_urls"] = urls
        subs = []
        for si in vdict.get("subtitleInfos") or []:
            if isinstance(si, dict) and si.get("Url"):
                subs.append(SubtitleInfo.model_validate(si))
        vdict["subtitles"] = subs
        payload["video"] = VideoMeta.model_validate(vdict)
    else:
        payload["video"] = None

    image_post = data.get("imagePost") or data.get("image_post_info")
    if isinstance(image_post, dict):
        img_urls: list[str] = []
        for img in image_post.get("images") or []:
            if isinstance(img, dict):
                u = _first_url(img.get("imageURL")) or _first_url(img.get("display_image"))
                if u:
                    img_urls.append(u)
        payload["images"] = img_urls
        if isinstance(image_post.get("title"), str):
            payload["image_title"] = image_post["title"]

    stats_dict = _merge_stats_dicts(data.get("stats") or data.get("statistics"), data.get("statsV2"))
    payload["stats"] = VideoStats.model_validate(stats_dict) if stats_dict else None

    effects = {str(e.get("ID") or ""): e for e in data.get("effectStickers") or [] if isinstance(e, dict)}
    payload["effects"] = [Effect(id=i, name=str(e.get("name") or "")) for i, e in effects.items() if i]

    challenges = data.get("challenges") or data.get("cha_list")
    if isinstance(challenges, list):
        # Normalize: challenges use "title", mobile cha_list uses "cha_name"/"cid"
        normalized = []
        for h in challenges:
            if not isinstance(h, dict):
                continue
            d = dict(h)
            if "id" not in d and "cid" in d:
                d["id"] = d["cid"]
            if "hashtagName" not in d:
                if "title" in d:
                    d["hashtagName"] = d["title"]
                elif "cha_name" in d:
                    d["hashtagName"] = d["cha_name"]
            normalized.append(d)
        payload["hashtags"] = [Hashtag.model_validate(h) for h in normalized]
    elif "hashtags" not in payload or not isinstance(payload.get("hashtags"), list):
        payload["hashtags"] = []
    return Video.model_validate(payload)


def extract_videos(items: list[dict[str, Any]]) -> list[Video]:
    # In lists, TikTok gives every video the effects of the whole page, so they are left out.
    return [extract_video({**it, "effectStickers": None}) for it in items if isinstance(it, dict) and it]


def extract_comment(data: dict[str, Any]) -> Comment:
    if not isinstance(data, dict):
        return Comment.model_validate({})
    payload = dict(data)
    user_raw = data.get("user")
    payload["user"] = extract_user(user_raw) if isinstance(user_raw, dict) else None
    return Comment.model_validate(payload)


def extract_hashtag_detail(data: dict[str, Any]) -> HashtagDetail:
    """Extract typed `HashtagDetail` from `/api/challenge/detail/` response."""
    info = data.get("challengeInfo") if isinstance(data.get("challengeInfo"), dict) else data
    if not isinstance(info, dict):
        return HashtagDetail.model_validate({})
    ch_raw = dict(info.get("challenge") or {}) if isinstance(info.get("challenge"), dict) else {}
    if "hashtagName" not in ch_raw and "title" in ch_raw:
        ch_raw["hashtagName"] = ch_raw["title"]
    stats_dict = _merge_stats_dicts(info.get("stats"), info.get("statsV2")) or {}
    return HashtagDetail(
        hashtag=Hashtag.model_validate(ch_raw),
        stats=HashtagStats.model_validate(stats_dict),
    )


def extract_effect(about: dict[str, Any], totals: dict[str, Any] | None = None) -> Effect:
    """Combine `/api/sticker/detail/` (who made it) with `/api/effect/detail/` (exact totals)."""
    info = about.get("stickerInfo") or {}
    sticker, author = info.get("sticker") or {}, info.get("author")
    exact = next((e for e in (totals or {}).get("sticker_infos") or [] if isinstance(e, dict)), {})
    return Effect(
        id=str(sticker.get("id") or exact.get("id") or ""),
        name=str(sticker.get("name") or exact.get("name") or ""),
        desc=str(sticker.get("desc") or exact.get("desc") or ""),
        icon_url=_first_url(sticker.get("coverUrls")) or _first_url(exact.get("icon_url")),
        video_count=exact.get("user_count") or 0,  # `stickerStats` can be 100 times too low
        view_count=exact.get("vv_count") or 0,
        create_time=int(exact.get("publish_time") or 0) // 1000,
        creator=extract_user(author) if isinstance(author, dict) and author.get("uniqueId") else None,
    )


def extract_hydration_scope(html: str) -> dict[str, Any]:
    """Extract `__DEFAULT_SCOPE__` JSON dict from TikTok's `__UNIVERSAL_DATA_FOR_REHYDRATION__` script tag."""
    m = _HYDRATION_RE.search(html or "")
    if not m:
        return {}
    try:
        parsed = json.loads(m.group(1))
    except Exception:
        return {}
    scope = parsed.get("__DEFAULT_SCOPE__") if isinstance(parsed, dict) else None
    return scope if isinstance(scope, dict) else {}


def extract_explore_categories(data: dict[str, Any]) -> list[ExploreCategory]:
    items = data.get("categoryList") or []
    return [ExploreCategory.model_validate(c) for c in items if isinstance(c, dict)]


def extract_playlist(data: dict[str, Any]) -> Playlist:
    if not isinstance(data, dict):
        return Playlist.model_validate({})
    creator_raw = data.get("creator")
    return Playlist.model_validate({
        "id": data.get("mixId") or data.get("id") or "",
        "name": data.get("mixName") or data.get("name") or "",
        "cover": data.get("cover"),
        "videoCount": data.get("videoCount") or 0,
        "creator": extract_user(creator_raw) if isinstance(creator_raw, dict) else None,
    })


def extract_playlists(data: dict[str, Any]) -> list[Playlist]:
    raw_list = data.get("playList") or data.get("mixList") or []
    return [extract_playlist(p) for p in raw_list if isinstance(p, dict)]


def extract_collections(data: dict[str, Any]) -> list[Collection]:
    return [
        Collection.model_validate({**c, "cover": _first_url(c.get("cover")), "is_public": c.get("status") == 3})
        for c in data.get("collectionList") or []
        if isinstance(c, dict)
    ]


def extract_search_suggestions(data: dict[str, Any]) -> list[SearchSuggestion]:
    out: list[SearchSuggestion] = []
    for entry in data.get("sug_list") or []:
        if not isinstance(entry, dict):
            continue
        wr_raw = entry.get("word_record")
        wr: dict[str, Any] = wr_raw if isinstance(wr_raw, dict) else {}
        ex_raw = entry.get("extra_info")
        ex: dict[str, Any] = ex_raw if isinstance(ex_raw, dict) else {}
        out.append(
            SearchSuggestion.model_validate({
                "content": entry.get("content") or wr.get("words_content") or "",
                "group_id": wr.get("group_id") or "",
                "words_source": wr.get("words_source") or "",
                "lang": ex.get("lang") or "",
                "is_personalized": ex.get("is_personalized") or False,
            })
        )
    return out


def _extract_stream_qualities(stream_data_str: Any) -> tuple[str | None, dict[str, str], dict[str, dict[str, str]]]:
    hls_url: str | None = None
    flv_urls: dict[str, str] = {}
    qualities: dict[str, dict[str, str]] = {}
    if not isinstance(stream_data_str, str) or not stream_data_str.startswith("{"):
        return hls_url, flv_urls, qualities
    try:
        parsed = json.loads(stream_data_str)
    except Exception:
        return hls_url, flv_urls, qualities
    qmap = parsed.get("data") if isinstance(parsed, dict) else None
    if not isinstance(qmap, dict):
        return hls_url, flv_urls, qualities
    for qname, qobj in qmap.items():
        if not isinstance(qobj, dict):
            continue
        main_raw = qobj.get("main")
        main: dict[str, Any] = main_raw if isinstance(main_raw, dict) else {}
        q_entry: dict[str, str] = {}
        for fmt in ("hls", "flv", "cmaf", "lls"):
            u = main.get(fmt)
            if isinstance(u, str) and u:
                q_entry[fmt] = u
        if q_entry:
            qualities[str(qname)] = q_entry
            if not hls_url and "hls" in q_entry:
                hls_url = q_entry["hls"]
            if "flv" in q_entry:
                flv_urls[str(qname)] = q_entry["flv"]
    return hls_url, flv_urls, qualities


def extract_live_room_from_user_api(data: dict[str, Any]) -> LiveRoom:
    """Parse `/api-live/user/room/` JSON payload into a typed `LiveRoom`."""
    inner_raw = data.get("data")
    inner: dict[str, Any] = inner_raw if isinstance(inner_raw, dict) else data
    if not isinstance(inner, dict):
        return LiveRoom.model_validate({})
    user_raw_v = inner.get("user")
    user_raw: dict[str, Any] = user_raw_v if isinstance(user_raw_v, dict) else {}
    stats_raw = inner.get("stats") if isinstance(inner.get("stats"), dict) else None
    room_raw_v = inner.get("liveRoom")
    room_raw: dict[str, Any] = room_raw_v if isinstance(room_raw_v, dict) else {}
    room_stats_v = room_raw.get("liveRoomStats")
    room_stats: dict[str, Any] = room_stats_v if isinstance(room_stats_v, dict) else {}
    owner = extract_user({"user": user_raw, "stats": stats_raw}) if user_raw else None
    stream_data_v = room_raw.get("streamData")
    pull_data_v = stream_data_v.get("pull_data") if isinstance(stream_data_v, dict) else None
    hls_url, flv_urls, qualities = _extract_stream_qualities(
        pull_data_v.get("stream_data") if isinstance(pull_data_v, dict) else None
    )
    return LiveRoom.model_validate({
        "room_id": user_raw.get("roomId") or room_raw.get("roomId") or "",
        "title": room_raw.get("title") or "",
        "status": room_raw.get("status") or 0,
        "viewer_count": room_stats.get("userCount") or 0,
        "enter_count": room_stats.get("enterCount") or 0,
        "start_time": room_raw.get("startTime") or 0,
        "cover_url": room_raw.get("coverUrl") or room_raw.get("squareCoverImg"),
        "hls_url": hls_url,
        "flv_urls": flv_urls,
        "stream_qualities": qualities,
        "owner": owner,
    })


def extract_live_gifts(data: dict[str, Any]) -> list[LiveGift]:
    """Parse `webcast.tiktok.com/webcast/gift/list/` JSON into typed `LiveGift` entries."""
    inner_raw = data.get("data")
    inner: dict[str, Any] = inner_raw if isinstance(inner_raw, dict) else data
    if not isinstance(inner, dict):
        return []
    raw_gifts: list[dict[str, Any]] = []
    top_gifts = inner.get("gifts")
    if isinstance(top_gifts, list) and top_gifts:
        raw_gifts = [g for g in top_gifts if isinstance(g, dict)]
    else:
        for page in inner.get("pages") or []:
            if isinstance(page, dict):
                for g in page.get("gifts") or []:
                    if isinstance(g, dict):
                        raw_gifts.append(g)
    out: list[LiveGift] = []
    seen_ids: set[int] = set()
    for g in raw_gifts:
        gid = g.get("id")
        if isinstance(gid, int) and gid in seen_ids:
            continue
        if isinstance(gid, int):
            seen_ids.add(gid)
        out.append(
            LiveGift.model_validate({
                "id": gid or 0,
                "name": g.get("name") or "",
                "diamond_count": g.get("diamond_count") or 0,
                "describe": g.get("describe") or "",
                "type": g.get("type") or 0,
                "combo": g.get("combo") or False,
                "icon_url": _first_url(g.get("icon")),
            })
        )
    return out


def extract_live_room_from_webcast(data: dict[str, Any]) -> LiveRoom:
    """Parse `webcast/room/info` `data` or `/api/search/live/full/` `raw_data` into `LiveRoom`."""
    inner_raw = data.get("data")
    inner: dict[str, Any] = inner_raw if isinstance(inner_raw, dict) else data
    if not isinstance(inner, dict):
        return LiveRoom.model_validate({})
    owner_raw = inner.get("owner") if isinstance(inner.get("owner"), dict) else None
    owner: User | None = None
    if owner_raw:
        norm = dict(owner_raw)
        if "uniqueId" not in norm and "unique_id" not in norm and "display_id" in norm:
            norm["uniqueId"] = norm["display_id"]
        if "id" not in norm and "id_str" in norm:
            norm["id"] = norm["id_str"]
        if "secUid" not in norm and "sec_uid" in norm:
            norm["secUid"] = norm["sec_uid"]
        owner = extract_user(norm)

    stream_url_v = inner.get("stream_url")
    stream_url: dict[str, Any] = stream_url_v if isinstance(stream_url_v, dict) else {}
    hls_url = stream_url.get("hls_pull_url") or None
    flv_raw = stream_url.get("flv_pull_url")
    flv_urls: dict[str, str] = (
        {str(k): str(v) for k, v in flv_raw.items() if isinstance(v, str) and v}
        if isinstance(flv_raw, dict)
        else {}
    )
    sdk_v = stream_url.get("live_core_sdk_data")
    sdk_pull = sdk_v.get("pull_data") if isinstance(sdk_v, dict) else None
    sdk_hls, sdk_flv, qualities = _extract_stream_qualities(
        sdk_pull.get("stream_data") if isinstance(sdk_pull, dict) else None
    )
    if not hls_url and sdk_hls:
        hls_url = sdk_hls
    for k, v in sdk_flv.items():
        flv_urls.setdefault(k, v)

    cover = _extract_avatar_url(inner.get("cover"))
    stats_v = inner.get("stats")
    stats_raw: dict[str, Any] = stats_v if isinstance(stats_v, dict) else {}
    return LiveRoom.model_validate({
        "room_id": inner.get("id_str") or inner.get("id") or "",
        "title": inner.get("title") or "",
        "status": inner.get("status") or 0,
        "viewer_count": inner.get("user_count") or 0,
        "enter_count": stats_raw.get("total_user") or stats_raw.get("enter_count") or 0,
        "start_time": inner.get("create_time") or inner.get("start_time") or 0,
        "cover_url": cover,
        "hls_url": hls_url,
        "flv_urls": flv_urls,
        "stream_qualities": qualities,
        "owner": owner,
    })
