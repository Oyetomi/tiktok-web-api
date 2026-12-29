"""`tiktokrapi app`: the report, who may ask for it, and LIVE events. No network beyond localhost."""
from __future__ import annotations

import http.client
import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from tiktokrapi import cli, exceptions
from tiktokrapi.app import AppServer, build_report
from tiktokrapi.app import server as app
from tiktokrapi.app.report import latest_posts, zone
from tiktokrapi.types import Hashtag, LiveRoom, User, Video
from tiktokrapi.webcast_proto import (
    LiveEvent,
    WebcastChatEvent,
    WebcastCommonData,
    WebcastGiftEvent,
    WebcastLikeEvent,
    WebcastRoomUserSeqEvent,
    WebcastSocialEvent,
    WebcastUser,
)

NOW = datetime(2026, 12, 29, 12, tzinfo=timezone.utc).timestamp()  # a Tuesday
DAY = 86400


def tagged(n: int, views: int, tag: str) -> Video:
    p = post(n, views, days=3 + n % 40)
    p.hashtags = [Hashtag(name=tag)]
    return p


def post(n: int, views: int, *, days: float = 0, likes: int = 0, pinned: bool = False, **more: Any) -> Video:
    return Video.model_validate({
        "id": str(n), "desc": f"post {n}", "createTime": int(NOW - days * DAY), "isPinnedItem": pinned,
        "author": {"uniqueId": "demo"}, "video": {"duration": 20, "cover": "https://p16.tiktokcdn.com/c.jpg"},
        "stats": {"playCount": views, "diggCount": likes, "commentCount": 0, "shareCount": 0, "collectCount": 0},
        **more,
    })


def person(**more: Any) -> User:
    return User.model_validate({"id": "1", "uniqueId": "demo", "nickname": "Demo", "secUid": "S", **more})


def report(posts: list[Video], **more: Any) -> dict[str, Any]:
    return build_report(person(), posts, now=NOW, **more)


# --- the report ---

def test_a_breakout_is_three_times_the_typical_post():
    r = report([post(i, 100, days=3 + i) for i in range(6)] + [post(7, 299, days=10), post(8, 300, days=11)])
    assert r["summary"]["typical_views"] == 100
    assert [p["id"] for p in r["posts"] if p["breakout"]] == ["8"]
    assert r["summary"]["breakouts"] == 1


def test_new_posts_dont_lower_the_typical_views():
    r = report([post(i, 1000, days=3 + i) for i in range(5)] + [post(10 + i, 5, days=0.1) for i in range(9)])
    assert r["summary"]["typical_views"] == 1000
    assert sum(p["fresh"] for p in r["posts"]) == 9


def test_an_old_pinned_post_is_left_out_but_a_recent_one_stays():
    posts = [post(1, 9, days=900, pinned=True), post(2, 9, days=4, pinned=True), post(3, 9, days=3), post(4, 9, days=5)]
    assert [p.id for p in latest_posts(posts)] == ["3", "2", "4"]


def test_no_posts_and_no_views_dont_break_the_report():
    empty = report([])
    assert empty["summary"] == {"posts": 0, "typical_views": 0, "breakouts": 0, "engagement": None, "per_week": None, "since": 0}
    unseen = report([post(i, 0, days=3 + i) for i in range(5)])
    assert unseen["summary"]["breakouts"] == 0
    assert unseen["posts"][0]["engagement"] is None
    assert unseen["reactions"][0] == {"kind": "likes", "all": None, "breakouts": None, "others": None, "verdict": "early"}
    json.dumps([empty, unseen], allow_nan=False)


def test_reactions_are_medians_per_thousand_views():
    r = report([post(i, 1000, likes=50, days=3 + i) for i in range(6)] + [post(9, 10_000, likes=2000, days=12)])
    assert r["reactions"][0] == {"kind": "likes", "all": 50, "breakouts": 200, "others": 50, "verdict": "early"}


def test_a_clear_difference_in_reactions_is_called_better():
    usual = [post(i, 1000, likes=50 + i, days=3 + i) for i in range(20)]
    big = [post(50 + i, 9000, likes=2000 + i, days=3 + i) for i in range(6)]
    verdicts = {x["kind"]: x["verdict"] for x in report(usual + big)["reactions"]}
    assert verdicts == {"likes": "better", "comments": "same", "shares": "same", "saves": "same"}


def test_times_are_shown_in_the_viewers_time_zone():
    # Tuesday 23:30 in London is already Wednesday in Lagos.
    p = post(1, 5, createTime=int(datetime(2026, 12, 22, 23, 30, tzinfo=timezone.utc).timestamp()))
    [row] = report([p])["posts"]
    assert (row["weekday"], row["hour"]) == (1, 23)
    [row] = report([p], tz=zone("Not/AZone", 60))["posts"]
    assert (row["weekday"], row["hour"]) == (2, 0)


@pytest.mark.parametrize("name", ["", "../../etc/passwd", "/etc/passwd", "Nowhere/Land"])
def test_an_unknown_time_zone_falls_back_to_the_offset(name):
    assert zone(name, -300).utcoffset(None).total_seconds() == -300 * 60
    assert zone(name, 99999).utcoffset(None).total_seconds() == 14 * 3600


def _groups(r: dict[str, Any], by: str) -> dict[str, dict[str, Any]]:
    return {g["name"]: g for g in r["patterns"][by]}


def test_a_clear_difference_is_called_better_and_one_huge_video_is_not():
    winners = [tagged(i, 5000 + i, "Win") for i in range(12)]
    plain = [post(50 + i, 100 + i, days=3 + i) for i in range(12)]
    win = _groups(report(winners + plain), "hashtag")
    assert win["#win"]["verdict"] == "better"
    assert len(win["#win"]["posts"]) == 12

    lucky = [tagged(i, v, "Luck") for i, v in enumerate([90, 100, 110, 9_000_000])]
    assert _groups(report(lucky + plain), "hashtag")["#luck"]["verdict"] in ("same", "worse")


def test_small_groups_and_groups_with_nearly_every_post_get_no_verdict():
    short = [post(i, 100 * i, days=3 + i, video={"duration": 9}) for i in range(1, 4)]
    r = _groups(report([post(20 + i, 100 + i, days=3 + i) for i in range(20)] + short), "length")
    assert (r["Under 15 s"]["verdict"], r["15 to 30 s"]["verdict"]) == ("early", "most")


def test_only_https_pictures_reach_the_page():
    r = build_report(person(avatarMedium="javascript:alert(1)"), [post(1, 5, video={"cover": "http://x/y.jpg"})], now=NOW)
    assert r["creator"]["avatar"] == ""
    assert r["posts"][0]["cover"] == ""


# --- names and problems ---

@pytest.mark.parametrize("text", ["Duolingo", " @duolingo ", "https://www.tiktok.com/@duolingo?lang=en", "tiktok.com/@duolingo/video/123"])
def test_username_reads_names_and_links(text):
    assert app.username(text) == "duolingo"


@pytest.mark.parametrize("text", ["", "@", "two words", "a/b", "https://example.com/@x", "x" * 41])
def test_username_refuses_anything_else(text):
    with pytest.raises(app.Problem):
        app.username(text)


def test_a_mistake_in_the_app_is_not_blamed_on_tiktok():
    with pytest.raises(ZeroDivisionError):
        app.explain(ZeroDivisionError(), "demo")


# --- LIVE events ---

def _common(at: float) -> WebcastCommonData:
    return WebcastCommonData(create_time=int(at * 1000))


def test_live_events_for_the_page():
    ada = WebcastUser(username="ada", nickname="Ada")
    gift = WebcastGiftEvent(from_user=ada, repeat_count=3, repeat_end=1)
    gift.name, gift.diamond_count = "Rose", 1
    assert app.live_event(LiveEvent(gift=gift)) == {
        "kind": "gift", "name": "Ada", "username": "ada", "gift": "Rose", "count": 3, "diamonds": 3}
    assert app.live_event(LiveEvent(chat=WebcastChatEvent(user=ada, content="hi"))) == {
        "kind": "chat", "name": "Ada", "username": "ada", "text": "hi"}
    assert app.live_event(LiveEvent(room_user_seq=WebcastRoomUserSeqEvent(viewer_count=7))) == {"kind": "viewers", "count": 7}
    assert app.live_event(LiveEvent()) is None


def test_only_events_with_an_earlier_time_count_as_sent_before():
    assert app.sent_before(LiveEvent(chat=WebcastChatEvent(common=_common(90))), 100)
    assert not app.sent_before(LiveEvent(chat=WebcastChatEvent(common=_common(110))), 100)
    assert not app.sent_before(LiveEvent(chat=WebcastChatEvent()), 100)  # no time given
    assert not app.sent_before(LiveEvent(room_user_seq=WebcastRoomUserSeqEvent()), 100)


# --- the server ---

class FakeClient:
    """Answers for a few made-up accounts and counts how often it is asked."""

    asked = 0
    events: Callable[[], Iterator[LiveEvent]] = staticmethod(lambda: iter(()))

    def __enter__(self) -> FakeClient:
        return self

    def __exit__(self, *_: Any) -> None:
        pass

    def user_detail(self, *, unique_id: str) -> User:
        type(self).asked += 1
        if unique_id == "missing":
            raise exceptions.NotFound("no such user")
        if unique_id == "limited":
            raise exceptions.RateLimited("slow down")
        if unique_id == "bug":
            raise ZeroDivisionError
        return person(uniqueId=unique_id, privateAccount=unique_id == "locked")

    def iter_user_posts(self, sec_uid: str, *, amount: int) -> Iterator[Video]:
        return iter([post(i, 100 + i, days=3 + i) for i in range(70)][:amount])

    def live_user_room(self, name: str) -> LiveRoom:
        return LiveRoom(room_id="1", title="Hello", status=4 if name == "off" else 2, viewer_count=5)

    def stream_live_events(self, room_id: str, **_: Any) -> Iterator[LiveEvent]:
        return self.events()


@pytest.fixture
def running(monkeypatch) -> Iterator[AppServer]:
    monkeypatch.setattr(FakeClient, "asked", 0)
    server = AppServer(new_client=FakeClient)  # type: ignore[arg-type]
    monkeypatch.setattr(server, "handle_error", lambda *_: None)  # don't print expected failures
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def ask(server: AppServer, path: str, **headers: str) -> tuple[int, str, http.client.HTTPMessage]:
    link = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
    try:
        link.request("GET", path, headers={k.replace("_", "-"): v for k, v in headers.items()})
        answer = link.getresponse()
        return answer.status, answer.read().decode(errors="replace"), answer.headers
    finally:
        link.close()


def test_only_this_computer_can_connect(running):
    assert running.server_address[0] == "127.0.0.1"


@pytest.mark.parametrize("path", ["/", "/api/creator?name=demo"])
def test_another_name_for_this_address_is_refused(running, path):
    # What a website sees after pointing its own name at 127.0.0.1.
    assert ask(running, path, Host=f"evil.example:{running.port}")[0] == 403
    assert ask(running, path, Host="127.0.0.1:1")[0] == 403
    assert ask(running, path, Host=f"localhost:{running.port}")[0] == 200


def test_other_websites_cant_use_the_api(running):
    for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Sec_Fetch_Site": "cross-site"}, {"Sec_Fetch_Site": "same-site"}):
        for path in ("/api/creator?name=demo", "/api/live?name=demo"):
            assert ask(running, path, **headers)[0] == 403
    assert FakeClient.asked == 0
    assert ask(running, "/api/creator?name=demo", Origin=running.url[:-1], Sec_Fetch_Site="same-origin")[0] == 200


@pytest.mark.parametrize("path", ["/../server.py", "/..%2fserver.py", "//etc/passwd", "/static/index.html", "/_next/", "/nope"])
def test_no_other_file_can_be_read(running, path):
    assert ask(running, path)[0] == 404


@pytest.mark.parametrize("path", ["/", "/live"])
def test_pages_only_run_the_scripts_they_came_with(running, path):
    status, html, headers = ask(running, path)
    policy = headers["Content-Security-Policy"]
    assert status == 200
    scripts = re.search(r"script-src ([^;]*)", policy)
    assert scripts and "unsafe" not in scripts[1] and "sha256-" in scripts[1]
    assert "connect-src 'self'" in policy and "frame-ancestors 'none'" in policy
    # Every file the page asks for is shipped with it.
    for src in re.findall(r'(?:src|href)="(/[^"]+)"', html):
        assert ask(running, src)[0] == 200, src


def test_a_report_is_kept_until_it_is_asked_for_again(running):
    status, body, _ = ask(running, "/api/creator?name=@Demo&tz=Africa/Lagos&offset=60")
    data = json.loads(body)
    assert status == 200
    assert (data["creator"]["username"], data["summary"]["posts"]) == ("demo", 60)
    ask(running, "/api/creator?name=demo")
    assert FakeClient.asked == 1
    ask(running, "/api/creator?name=demo&fresh=1")
    assert FakeClient.asked == 2


@pytest.mark.parametrize(("name", "status", "says"), [
    ("missing", 404, "no TikTok account called @missing"),
    ("locked", 403, "private account"),
    ("limited", 502, "didn't answer"),
    ("two%20words", 400, "doesn't look like"),
])
def test_problems_are_explained(running, name, status, says):
    got, body, _ = ask(running, f"/api/creator?name={name}")
    assert got == status
    assert says in json.loads(body)["error"]["title"]


def stream(server: AppServer, name: str) -> list[dict[str, Any]]:
    status, body, headers = ask(server, f"/api/live?name={name}")
    assert (status, headers["Content-Type"]) == (200, "text/event-stream")
    return [item for line in body.splitlines() if line.startswith("data: ") for item in json.loads(line[6:])]


def test_live_marks_what_was_sent_before_you_joined(running, monkeypatch):
    def events() -> Iterator[LiveEvent]:
        ada, now = WebcastUser(username="ada"), time.time()
        yield LiveEvent(chat=WebcastChatEvent(common=_common(now - 60), user=ada, content="old"))
        yield LiveEvent(social=WebcastSocialEvent(common=_common(now - 60), user=ada, action=1))
        yield LiveEvent(like=WebcastLikeEvent(common=_common(now - 60), user=ada, count=9, total=9))
        yield LiveEvent(chat=WebcastChatEvent(common=_common(now), user=ada, content="new"))

    monkeypatch.setattr(FakeClient, "events", staticmethod(events))
    got = stream(running, "demo")
    assert [(i["kind"], i.get("text"), i.get("earlier")) for i in got] == [
        ("room", None, None), ("chat", "old", True), ("chat", "new", None)]


def test_live_problems_arrive_as_events(running, monkeypatch):
    assert stream(running, "off")[0]["title"] == "@off isn't LIVE right now."
    assert stream(running, "two%20words")[0]["kind"] == "problem"

    def lost() -> Iterator[LiveEvent]:
        raise exceptions.LiveDisconnected("gone")
        yield

    monkeypatch.setattr(FakeClient, "events", staticmethod(lost))
    assert stream(running, "demo")[-1]["title"] == "The connection to this LIVE was lost."


def test_open_lives_are_limited_and_the_place_is_given_back(running):
    for _ in range(app.MAX_STREAMS):
        assert running.streams.acquire(blocking=False)
    assert "already open" in stream(running, "demo")[0]["title"]
    running.streams.release()
    assert stream(running, "demo")[0]["kind"] == "room"
    assert stream(running, "demo")[0]["kind"] == "room"  # the first one gave its place back


def test_closing_a_live_stops_reading_it():
    stopped = threading.Event()

    class Endless(FakeClient):
        def stream_live_events(self, room_id: str, *, stop: Callable[[], bool], **_: Any) -> Iterator[LiveEvent]:
            while not stop():
                yield LiveEvent(room_user_seq=WebcastRoomUserSeqEvent(viewer_count=1))
                time.sleep(0.01)
            stopped.set()

    with AppServer(new_client=Endless) as server:  # type: ignore[arg-type]
        batches = server.live("demo")
        assert next(batches)[0]["kind"] == "room"
        batches.close()
        assert stopped.wait(5)


def test_the_shipped_page_has_its_licenses():
    assert {f"/licenses/{n}.txt" for n in ("ibm-plex", "phosphor-icons", "packages")} <= set(app.static_files())
    assert app.static_files(Path("/nowhere")) == {}


# --- the command ---

@pytest.fixture
def opened(monkeypatch) -> list[str]:
    urls: list[str] = []
    monkeypatch.setattr(cli.webbrowser, "open", urls.append)

    def interrupt(self: AppServer) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(AppServer, "serve_forever", interrupt)
    return urls


def test_app_command_opens_the_browser(opened, capsys):
    assert cli.main(["app", "--port", "0"]) in (0, None)
    out = capsys.readouterr().out
    assert opened and opened[0] in out
    assert out.rstrip().endswith("Stopped.")


def test_app_command_can_leave_the_browser_alone(opened):
    cli.main(["app", "--port", "0", "--no-open"])
    assert opened == []


def test_app_command_uses_a_free_port_unless_one_was_asked_for(opened, monkeypatch, capsys):
    with AppServer() as taken:
        monkeypatch.setattr(cli, "DEFAULT_APP_PORT", taken.port)
        cli.main(["app"])
        assert opened[0] != taken.url
        with pytest.raises(SystemExit) as stop:
            raise SystemExit(cli.main(["app", "--port", str(taken.port)]))
        assert stop.value.code
        assert f"Port {taken.port} can't be used." in capsys.readouterr().err
