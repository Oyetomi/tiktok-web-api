"""Analytics, blocked accounts, follow requests, and collections, with replies shaped like TikTok's."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import pytest

from tiktokrapi import exceptions
from tiktokrapi._ui import UI
from tiktokrapi.cli import _build_parser, _by_period, show_account_analytics, show_video_analytics
from tiktokrapi.endpoints import analytics as ep
from tiktokrapi.endpoints import users as ep_users
from tiktokrapi.services import (
    AnalyticsService,
    AsyncAnalyticsService,
    AsyncUserService,
    UserService,
)

NOW = datetime(2026, 12, 29, 15, 30, tzinfo=timezone.utc)
VIDEO_ID = "7668397906239425813"


def ok(value=None):
    return {"status": 0} if value is None else {"status": 0, "value": value}


def shares(**parts):
    return ok([{"key": k, "str_value": "", "value": v} for k, v in parts.items()])


def account_reply():
    return {
        "vv_history": [ok(10), ok(), ok(30), ok(5), ok(5), ok(50), {"status": 2}],
        "like_history": [ok(1)] * 7,
        "reached_audience_history": [ok(4)] * 7,
        "follower_num_history": [ok(100 + i) for i in range(7)],
        "follower_num": ok(106),
        "video_page_percent": shares(**{"For You": 0.75, "Search": 0.25}),
        "follower_gender_percent": {"status": 3},
        "follower_age_distribution": {"status": 2},
    }


def video_reply():
    def live(value):
        return {"value": ok(value), "value_compare_previous_day": ok(0), "is_after_7d": True}

    return {
        "video_info": {
            "aweme_id": VIDEO_ID, "desc": "Street food", "create_time": 1_760_000_000,
            "statistics": {"play_count": 1200, "digg_count": 80, "comment_count": 4, "share_count": 2},
        },
        "realtime_total_video_views": live(1200),
        "realtime_video_view_history": {
            "status": 0, "total": 1200,
            "list": [{"key": "1766880000", "value": 700}, {"key": "1766966400", "value": 500}],
        },
        "video_total_duration_realtime": live(5400.5),
        "video_per_duration_realtime": live(4.5),
        "video_finish_rate_realtime": live(0.31),
        "realtime_new_followers": live(0),
        "video_traffic_source_percent_realtime": {"value": shares(**{"For You": 0.996, "Others": 0.004})},
        "video_region_percent": shares(NG=0.9, GB=0.1),
        "item_search_terms": {"status": 2},
    }


class Http:
    """Answers each path from `replies`: one reply, or a list with one reply per page."""

    def __init__(self, **replies):
        self.replies = {path.replace("__", "/"): r for path, r in replies.items()}
        self.specs = []

    def execute(self, spec):
        self.specs.append(spec)
        if spec.path.endswith("account/info/"):
            return {"data": {"user_id_str": "42", "sec_user_id": "MS4wLjME"}}
        reply = next(r for path, r in self.replies.items() if path in spec.path)
        return reply.pop(0) if isinstance(reply, list) else reply


class AsyncHttp(Http):
    async def execute(self, spec):
        return Http.execute(self, spec)


def run_both(make_sync, make_async, call, **replies):
    """Run the same call on the sync and async service, and return both results and transports."""
    copies = [json.loads(json.dumps(replies)) for _ in range(2)]
    sync_http, async_http = Http(**copies[0]), AsyncHttp(**copies[1])

    async def go():
        out = call(make_async(async_http))
        return [x async for x in out] if hasattr(out, "__aiter__") else await out

    result = call(make_sync(sync_http))
    result = list(result) if hasattr(result, "__next__") else result
    return result, asyncio.run(go()), sync_http, async_http


# --- analytics ------------------------------------------------------------------------------


def test_account_request_asks_for_the_period_both_ways():
    spec = ep.build_account_analytics(28)
    asked = json.loads(spec.params["type_requests"])
    assert spec.path == "/aweme/v2/data/insight/"
    assert {"insigh_type": "vv_history", "days": 28, "end_days": 1} in asked
    assert {"insigh_type": "follower_gender_percent", "range": 2} in asked


def test_traffic_sources_are_asked_for_by_another_name_than_the_answer():
    asked = json.loads(ep.build_account_analytics(28).params["type_requests"])
    assert {"insigh_type": "vv_traffic_source", "days": 28, "end_days": 1} in asked
    assert "video_page_percent" not in {r["insigh_type"] for r in asked}
    a = ep.parse_account_analytics(account_reply(), days=7, now=NOW)
    assert [(s.name, s.share) for s in a.traffic_sources] == [("For You", 0.75), ("Search", 0.25)]


@pytest.mark.parametrize("days", [0, 1, 30, 400])
def test_unsupported_periods_are_refused_before_asking(days):
    with pytest.raises(ValueError, match="7, 28, 60, 365"):
        ep.build_account_analytics(days)


def test_days_run_from_oldest_to_yesterday():
    a = ep.parse_account_analytics(account_reply(), days=7, now=NOW)
    assert [p.time.day for p in a.views.points] == [22, 23, 24, 25, 26, 27, 28]
    assert [p.value for p in a.views.points] == [10, 0, 30, 5, 5, 50, None]
    assert a.views.total == 100


def test_running_counts_and_unique_viewers_are_not_added_up():
    a = ep.parse_account_analytics(account_reply(), days=7, now=NOW)
    assert a.likes.total == 7
    assert a.reached_viewers.total is None
    assert a.follower_history.total is None
    assert a.follower_history.points[-1].value == a.followers == 106


def test_missing_figures_say_why():
    a = ep.parse_account_analytics(account_reply(), days=7, now=NOW)
    assert a.follower_genders == []
    assert a.unavailable == {
        "follower_genders": "not_enough_followers",
        "follower_ages": "not_ready",
        "follower_countries": "not_returned",
    }
    assert ep.parse_account_analytics({}, days=7, now=NOW).views.points == []


def test_an_unknown_status_is_passed_on():
    a = ep.parse_account_analytics({"follower_num": {"status": 100}}, now=NOW)
    assert a.followers is None
    assert a.unavailable["followers"] == "status_100"


def test_video_analytics_on_both_clients():
    a, same, http, _ = run_both(
        AnalyticsService, AsyncAnalyticsService,
        lambda s: s.video(f"https://www.tiktok.com/@me/video/{VIDEO_ID}") if isinstance(s, AnalyticsService)
        else s.video(VIDEO_ID),
        insight=video_reply(),
    )
    assert a == same
    assert {r["aweme_id"] for r in json.loads(http.specs[0].params["type_requests"])} == {VIDEO_ID}
    assert a.video.id == VIDEO_ID
    assert (a.views, a.total_watch_seconds, a.average_watch_seconds, a.finish_rate) == (1200, 5400.5, 4.5, 0.31)
    assert a.new_followers == 0
    assert [(p.time.isoformat(), p.value) for p in a.view_history.points][0] == ("2025-12-28T00:00:00+00:00", 700)
    assert [(s.name, s.share) for s in a.viewer_countries] == [("NG", 0.9), ("GB", 0.1)]
    assert a.unavailable["search_terms"] == "not_ready"


def test_someone_elses_post_is_an_error_not_an_empty_result():
    reply = {"status_code": 0, "status_msg": ""}
    with pytest.raises(exceptions.NotFound, match="your own account"):
        AnalyticsService(Http(insight=reply)).video(VIDEO_ID)
    with pytest.raises(exceptions.NotFound, match="your own account"):
        asyncio.run(AsyncAnalyticsService(AsyncHttp(insight=reply)).video(VIDEO_ID))


# --- blocked accounts, follow requests, collections -----------------------------------------


def test_blocked_users_follow_every_page():
    def page(name, offset, more):
        return {"userList": [{"user": {"id": name, "uniqueId": name}, "stats": {"followerCount": 5}}],
                "offset": offset, "hasMore": more}

    users, same, http, _ = run_both(
        UserService, AsyncUserService, lambda s: s.iter_blocked(),
        user_list=[page("ann", 20, True), page("bob", 40, False)],
    )
    assert users == same
    assert [(u.unique_id, u.stats.follower_count) for u in users] == [("ann", 5), ("bob", 5)]
    assert [s.params["offset"] for s in http.specs] == [0, 20]


def test_an_empty_block_list_has_no_user_list():
    assert ep_users.parse_blocked_users_page({"status_code": 0, "hasMore": False}) == ([], 0, False)


def test_follow_requests_page_by_time_and_use_your_own_id():
    users, same, http, _ = run_both(
        UserService, AsyncUserService, lambda s: s.iter_follow_requests(),
        request__list=[
            {"request_users": [{"uid": "1", "unique_id": "ann"}], "min_time": 1700, "has_more": True},
            {"request_users": [{"uid": "2", "unique_id": "bob"}], "min_time": 1600, "has_more": False},
        ],
    )
    asked = [s.params for s in http.specs if "request/list" in s.path]
    assert users == same
    assert [u.unique_id for u in users] == ["ann", "bob"]
    assert [(p["user_id"], p["max_time"]) for p in asked] == [("42", 0), ("42", 1700)]


def test_only_your_own_collections_include_private_ones():
    reply = {"collectionList": [
        {"collectionId": "9", "name": "Recipes", "total": "12", "status": 3, "cover": {"urlList": ["https://c/1.jpg"]}},
        {"collectionId": "8", "name": "Secret", "total": "1", "status": 1, "cover": "https://c/2.jpg"},
    ], "cursor": "2", "hasMore": False}
    (mine, cursor, more), same, http, _ = run_both(
        UserService, AsyncUserService, lambda s: s.collections(), collection_list=reply)
    assert (mine, cursor, more) == same
    assert (cursor, more) == (2, False)
    assert [(c.id, c.video_count, c.is_public, c.cover) for c in mine] == [
        ("9", 12, True, "https://c/1.jpg"), ("8", 1, False, "https://c/2.jpg")]
    assert (http.specs[-1].params["secUid"], http.specs[-1].params["publicOnly"]) == ("MS4wLjME", "false")

    _, _, http, _ = run_both(
        UserService, AsyncUserService, lambda s: s.collections("MS4wLjOTHER"), collection_list=reply)
    assert (http.specs[-1].params["secUid"], http.specs[-1].params["publicOnly"]) == ("MS4wLjOTHER", "true")


def test_collection_videos():
    videos, same, http, _ = run_both(
        UserService, AsyncUserService, lambda s: s.iter_collection_videos("9", amount=1),
        collection__item_list={"itemList": [{"id": "1", "desc": "a"}, {"id": "2"}], "cursor": "30", "hasMore": True},
    )
    assert videos == same
    assert [v.id for v in videos] == ["1"]
    assert http.specs[0].params["collectionId"] == "9"


def test_your_own_lists_need_a_login():
    class LoggedOut(Http):
        def execute(self, spec):
            return {"data": {}}

    for call in (UserService.follow_requests, UserService.collections):
        with pytest.raises(exceptions.AuthError):
            call(UserService(LoggedOut()))


# --- command line ---------------------------------------------------------------------------


def test_account_screen(capsys):
    show_account_analytics(UI(width=80), ep.parse_account_analytics(account_reply(), days=7, now=NOW))
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0] == "Your analytics  last 7 days"
    assert lines[2].split() == ["100", "0", "7", "0", "0", "106"]
    longest = max(lines, key=lambda ln: ln.count("━"))
    assert longest.startswith(("27 Dec", "For You"))
    assert "28 Dec  not ready yet" in out
    assert "Follower gender" in out and "needs more followers" in out
    assert "Follower age" in out and "Follower country" in out


def test_video_screen(capsys):
    show_video_analytics(UI(width=80), ep.parse_video_analytics(video_reply()))
    out = capsys.readouterr().out
    assert out.startswith("Street food")
    for text in ("1.2K", "new followers", "4.5s", "1:30:00", "31%", ">99%", "<1%", "NG"):
        assert text in out


@pytest.mark.parametrize(("days", "rows"), [(7, 7), (28, 4), (60, 6), (365, 13)])
def test_every_period_fits_on_one_screen(days, rows):
    a = ep.parse_account_analytics({"vv_history": [ok(1)] * days}, days=days, now=NOW)
    items = _by_period(a.views.points, days)
    assert len(items) == rows
    assert sum(size for _, size, _ in items) == days


def test_only_real_periods_can_be_asked_for(capsys):
    assert _build_parser().parse_args(["analytics", "--days", "28"]).days == 28
    with pytest.raises(SystemExit):
        _build_parser().parse_args(["analytics", "--days", "30"])
    capsys.readouterr()
