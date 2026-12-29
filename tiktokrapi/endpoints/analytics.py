"""Sans-I/O specs for the analytics TikTok Studio shows about your own account and posts."""
from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any

from ..extractors import extract_video
from ..types import (
    AccountAnalytics,
    AnalyticsPoint,
    AnalyticsSeries,
    AnalyticsShare,
    VideoAnalytics,
)
from . import RequestSpec

# Days covered -> TikTok's code for the same period in breakdown requests.
PERIODS = {7: 1, 28: 2, 60: 3, 365: 4}

NOT_RETURNED = -1  # ours, for a figure that TikTok left out of its reply
UNAVAILABLE = {
    NOT_RETURNED: "not_returned",
    1: "not_available",
    2: "not_ready",
    3: "not_enough_followers",
    4: "not_available_for_a_year",
    5: "invalid_period",
    6: "tiktok_error",
    7: "not_enough_data",
}

ACCOUNT_SERIES = {
    "views": "vv_history",
    "profile_views": "pv_history",
    "likes": "like_history",
    "comments": "comment_history",
    "shares": "share_history",
    "reached_viewers": "reached_audience_history",
    "follower_history": "follower_num_history",
}
ACCOUNT_SHARES = {
    "traffic_sources": "video_page_percent",
    "follower_genders": "follower_gender_percent",
    "follower_ages": "follower_age_distribution",
    "follower_countries": "follower_region_percent",
}
# Daily figures that would count the same people twice if they were added up.
NOT_ADDITIVE = {"reached_viewers", "follower_history"}
VIDEO_VALUES = {
    "views": ("video_view_realtime", "realtime_total_video_views"),
    "total_watch_seconds": ("video_total_duration_realtime",) * 2,
    "average_watch_seconds": ("video_per_duration_realtime",) * 2,
    "finish_rate": ("video_finish_rate_realtime",) * 2,
    "new_followers": ("video_new_follower_realtime", "realtime_new_followers"),
}
VIDEO_SHARES = {
    "traffic_sources": "video_traffic_source_percent_realtime",
    "search_terms": "item_search_terms",
    "viewer_genders": "video_gender_percent",
    "viewer_ages": "video_age_distribution",
    "viewer_countries": "video_region_percent",
}


def build_insights(requests: Iterable[dict[str, Any]], *, tz_offset: int = 0) -> RequestSpec:
    """`insigh_type` is TikTok's own spelling."""
    return RequestSpec(
        path="/aweme/v2/data/insight/",
        params={
            "tz_offset": tz_offset,
            "type_requests": json.dumps(list(requests), separators=(",", ":")),
        },
        from_page="fyp",
    )


def build_account_analytics(days: int = 7) -> RequestSpec:
    if days not in PERIODS:
        raise ValueError(f"days must be one of {', '.join(map(str, PERIODS))}")
    return build_insights([
        *(
            {"insigh_type": key, "days": days, "end_days": 1}
            for key in (*ACCOUNT_SERIES.values(), "vv_traffic_source")  # answered as video_page_percent
        ),
        *(
            {"insigh_type": key, "range": PERIODS[days]}
            for key in (*ACCOUNT_SHARES.values(), "follower_num")
            if key != "video_page_percent"
        ),
    ])


def build_video_analytics(video_id: str) -> RequestSpec:
    keys = ["video_info", *(ask for ask, _ in VIDEO_VALUES.values()), *VIDEO_SHARES.values()]
    return build_insights({"insigh_type": key, "aweme_id": video_id} for key in keys)


def _entry(data: dict[str, Any], key: str) -> dict[str, Any]:
    """`{"status": .., "value": ..}`, which the realtime figures nest one level deeper."""
    entry = data.get(key)
    if isinstance(entry, dict) and isinstance(entry.get("value"), dict):
        entry = entry["value"]
    return entry if isinstance(entry, dict) else {"status": NOT_RETURNED}


def _reason(entry: dict[str, Any]) -> str | None:
    status = entry.get("status") or 0
    return UNAVAILABLE.get(status, f"status_{status}") if status else None


def _values(data: dict[str, Any], keys: dict[str, str], missing: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, key in keys.items():
        entry = _entry(data, key)
        reason = _reason(entry)
        if reason:
            missing[name] = reason
        else:
            out[name] = entry.get("value") or 0
    return out


def _shares(data: dict[str, Any], keys: dict[str, str], missing: dict[str, str]) -> dict[str, Any]:
    return {
        name: [
            AnalyticsShare(name=str(item.get("key") or ""), share=item.get("value") or 0.0)
            for item in (value or [])
            if isinstance(item, dict)
        ]
        for name, value in _values(data, keys, missing).items()
    }


def _daily(entries: Any, days: int, today: datetime, *, add_up: bool) -> AnalyticsSeries:
    """TikTok sends one undated entry per day, oldest first, ending yesterday (UTC)."""
    points = [
        AnalyticsPoint(
            time=today - timedelta(days=days - i),
            value=None if _reason(entry) else entry.get("value") or 0,
        )
        for i, entry in enumerate(entries if isinstance(entries, list) else [])
        if isinstance(entry, dict)
    ]
    return AnalyticsSeries(points=points, total=sum(p.value or 0 for p in points) if add_up else None)


def parse_account_analytics(
    data: dict[str, Any], *, days: int = 7, now: datetime | None = None
) -> AccountAnalytics:
    today = (now or datetime.now(timezone.utc)).replace(hour=0, minute=0, second=0, microsecond=0)
    missing: dict[str, str] = {}
    return AccountAnalytics.model_validate({
        "days": days,
        **{
            name: _daily(data.get(key), days, today, add_up=name not in NOT_ADDITIVE)
            for name, key in ACCOUNT_SERIES.items()
        },
        **_values(data, {"followers": "follower_num"}, missing),
        **_shares(data, ACCOUNT_SHARES, missing),
        "unavailable": missing,
    })


def parse_video_analytics(data: dict[str, Any]) -> VideoAnalytics:
    missing: dict[str, str] = {}
    raw = data.get("realtime_video_view_history")
    history: dict[str, Any] = raw if isinstance(raw, dict) else {}
    points = [
        AnalyticsPoint(time=datetime.fromtimestamp(int(p["key"]), timezone.utc), value=p.get("value") or 0)
        for p in history.get("list") or []
        if isinstance(p, dict) and str(p.get("key", "")).isdigit()
    ]
    return VideoAnalytics.model_validate({
        "video": extract_video(data.get("video_info") or {}),
        "view_history": AnalyticsSeries(points=points, total=history.get("total")),
        **_values(data, {name: reply for name, (_, reply) in VIDEO_VALUES.items()}, missing),
        **_shares(data, VIDEO_SHARES, missing),
        "unavailable": missing,
    })
