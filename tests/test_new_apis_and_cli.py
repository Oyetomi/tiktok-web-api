"""Unit tests for Step 3 verified APIs (HTML hydration fallbacks, Explore, Playlists,
Search suggestions, TikTok LIVE) and expanded CLI commands (batch download + archive,
explore, live, playlist, actions, dm, doctor)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tiktokrapi import (
    AsyncClient,
    Client,
    ExploreCategory,
    LiveRoom,
    Playlist,
    SearchSuggestion,
    cli,
    exceptions,
)
from tiktokrapi.im_proto import IMResponse, SendMessageResult
from tiktokrapi.types import Music, User, UserStats, Video, VideoMeta, VideoStats


class _FakeSigner:
    ua = "FakeUA/1.0"

    def sign(self, url, *, body="", counters=None, ubcode=8):
        return f"{url}&X-Bogus=B&X-Gnarly=G"

    def close(self):
        pass


class _FakeResp:
    def __init__(self, status_code=200, text="{}", headers=None, content=None, url="https://www.tiktok.com/"):
        self.status_code = status_code
        self.text = text
        self.content = content if content is not None else text.encode()
        self.cookies = SimpleNamespace(jar=[])
        self.headers = headers or {}
        self.url = url

    def json(self):
        return json.loads(self.text)


def _html_hydration(scope: dict) -> str:
    payload = json.dumps({"__DEFAULT_SCOPE__": scope})
    return f'<html><head><script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">{payload}</script></head></html>'


# --- 1. HTML hydration fallbacks (sync + async) ---------------------------------------------


def test_user_detail_and_video_info_html_hydration_fallbacks():
    user_html = _html_hydration({
        "webapp.user-detail": {
            "userInfo": {
                "user": {
                    "id": "101",
                    "uniqueId": "khaby.lame",
                    "nickname": "Khaby",
                    "secUid": "MS4wLj_KHABY",
                    "verified": True,
                },
                "stats": {"followerCount": 162_800_000, "videoCount": 1200},
            }
        }
    })
    video_html = _html_hydration({
        "webapp.video-detail": {
            "itemInfo": {
                "itemStruct": {
                    "id": "7721813467463978271",
                    "desc": "hydrated video",
                    "createTime": 1797874809,
                    "author": {"id": "101", "uniqueId": "khaby.lame", "nickname": "Khaby", "secUid": "MS4wLj_KHABY"},
                }
            }
        }
    })

    # Sync Client falls back on TikTok's real malformed JS literal `{ statusCode: -1, userInfo: {} }`
    c = Client(signer=_FakeSigner(), warmup=False)
    c.http._send_once = lambda *a, **kw: _FakeResp(text="{\n    statusCode: -1,\n    userInfo: {}\n}")
    c.http.raw_request = lambda method, url, **kw: _FakeResp(
        text=video_html if "/video/" in url else user_html
    )
    u = c.user_detail(unique_id="khaby.lame")
    assert u.id == "101" and u.sec_uid == "MS4wLj_KHABY"
    v = c.video_info("7721813467463978271")
    assert v.desc == "hydrated video"
    c.close()

    # Native AsyncClient uses the exact same HTML fallback
    async def _run():
        async with await AsyncClient.create(signer=_FakeSigner(), warmup=False) as ac:
            async def bad_api(*a, **kw):
                return _FakeResp(text="{\n    statusCode: -1,\n    userInfo: {}\n}")

            async def raw_html(method, url, **kw):
                return _FakeResp(text=video_html if "/video/" in url else user_html)

            ac.http._send_once = bad_api
            ac.http.raw_request = raw_html  # type: ignore[method-assign]
            au = await ac.user_detail(unique_id="khaby.lame")
            av = await ac.video_info("7721813467463978271")
            return au, av

    au, av = asyncio.run(_run())
    assert au.sec_uid == "MS4wLj_KHABY"
    assert av.desc == "hydrated video"


# --- 2. Explore, Playlists, Search Suggest, and TikTok LIVE APIs ----------------------------


def test_explore_playlists_search_suggest_and_live_apis():
    live_raw_data = json.dumps({
        "id_str": "7724649798930483976",
        "status": 2,
        "title": "Ranked Grind!",
        "user_count": 144,
        "start_time": 1798531110,
        "owner": {
            "id_str": "999",
            "display_id": "rbkplays_",
            "nickname": "RBK",
            "sec_uid": "MS4wLj_RBK",
        },
        "stream_url": {
            "hls_pull_url": "https://cdn.example.com/live/index.m3u8",
            "flv_pull_url": {"HD1": "https://cdn.example.com/live/hd.flv"},
        },
    })

    stream_data_blob = json.dumps({
        "data": {
            "hd": {"main": {"hls": "https://cdn.example.com/hd.m3u8", "flv": "https://cdn.example.com/hd.flv"}}
        }
    })

    c = Client(signer=_FakeSigner(), warmup=False)

    def fake_send(method, url, headers, body):
        if "/api/explore/category_list/" in url:
            return _FakeResp(text=json.dumps({
                "categoryList": [
                    {"type": 120, "name": "All", "text": "pc_web_explorePage_all"},
                    {"type": 104, "name": "Comedy", "text": "pc_web_explorePage_topics_comedy"},
                ]
            }))
        if "/api/explore/item_list/" in url:
            assert "categoryType=104" in url
            return _FakeResp(text=json.dumps({
                "itemList": [{"id": "501", "desc": "funny", "author": {"uniqueId": "comic"}}],
                "hasMore": True,
            }))
        if "/api/user/playlist/" in url:
            return _FakeResp(text=json.dumps({
                "playList": [
                    {
                        "id": "7353691648330566443",
                        "mixId": "7353691648330566443",
                        "mixName": "Best Clips",
                        "videoCount": 4,
                        "cover": "https://cdn.example.com/c.jpg",
                    }
                ],
                "cursor": 1,
                "hasMore": False,
            }))
        if "/api/mix/item_list/" in url:
            return _FakeResp(text=json.dumps({
                "itemList": [{"id": "801", "desc": "clip 1", "author": {"uniqueId": "zachking"}}],
                "cursor": 1,
                "hasMore": False,
            }))
        if "/api/search/general/preview/" in url:
            return _FakeResp(text=json.dumps({
                "sug_list": [
                    {
                        "content": "street food lagos",
                        "word_record": {"group_id": "12", "words_source": "sug"},
                        "extra_info": {"lang": "en", "is_personalized": "1"},
                    }
                ]
            }))
        if "/api/search/live/full/" in url:
            return _FakeResp(text=json.dumps({
                "data": [{"live_info": {"raw_data": live_raw_data}}],
                "cursor": 10,
                "has_more": 0,
            }))
        if "/api-live/user/room/" in url:
            status = 2 if "rbkplays_" in url else 4
            return _FakeResp(text=json.dumps({
                "data": {
                    "user": {"id": "999", "uniqueId": "rbkplays_", "roomId": "7724649798930483976"},
                    "liveRoom": {
                        "title": "Ranked Grind!",
                        "status": status,
                        "startTime": 1798531110,
                        "liveRoomStats": {"userCount": 146, "enterCount": 1200},
                        "streamData": {"pull_data": {"stream_data": stream_data_blob}},
                    },
                }
            }))
        return _FakeResp()

    c.http._send_once = fake_send
    c.http.raw_request = lambda method, url, **kw: _FakeResp(
        text=json.dumps({"data": json.loads(live_raw_data)})
    )

    cats = c.explore_categories()
    assert [cat.name for cat in cats] == ["All", "Comedy"]
    exp_vids, has_more = c.explore("Comedy", count=5)
    assert [v.id for v in exp_vids] == ["501"] and has_more is True
    with pytest.raises(exceptions.NotFound):
        c.explore("NonexistentCategory")

    pls = list(c.iter_user_playlists("MS4wLj_ZACH"))
    assert len(pls) == 1 and pls[0].name == "Best Clips" and pls[0].video_count == 4
    pl_vids = list(c.iter_playlist_videos(pls[0].id))
    assert [v.id for v in pl_vids] == ["801"]

    sugs = c.search_suggest("street")
    assert len(sugs) == 1 and sugs[0].content == "street food lagos" and sugs[0].is_personalized is True

    rooms = list(c.iter_search_live("gaming"))
    assert len(rooms) == 1 and rooms[0].is_live is True and rooms[0].viewer_count == 144

    assert c.is_user_live("@rbkplays_") is True
    assert c.is_user_live("@offline_user") is False
    ur = c.live_user_room("rbkplays_")
    assert ur.hls_url == "https://cdn.example.com/hd.m3u8"
    assert ur.url == "https://www.tiktok.com/@rbkplays_/live"

    ri = c.live_room_info("7724649798930483976")
    assert ri.room_id == "7724649798930483976" and ri.hls_url == "https://cdn.example.com/live/index.m3u8"
    c.close()


# --- 3. Expanded CLI commands & batch download with archive ---------------------------------


def _sample_user(name: str = "khaby.lame") -> User:
    return User(
        id="1",
        uniqueId=name,
        nickname="Khaby",
        secUid="MS4wLj_T",
        stats=UserStats(followerCount=1000),
    )


def _sample_video(vid: str = "7001") -> Video:
    return Video(
        id=vid,
        desc=f"Video {vid}",
        createTime=1797874809,
        author=_sample_user(),
        video=VideoMeta(width=720, height=1280, duration=12),
        stats=VideoStats(playCount=500, diggCount=25),
    )


def test_expanded_cli_commands_and_batch_archive(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    recorded_actions: list[tuple] = []

    class _MockClient:
        http = SimpleNamespace(is_logged_in=True)

        def __init__(self, proxy=None, delay_range=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def explore_categories(self):
            return [ExploreCategory(type=120, name="All", text="all"), ExploreCategory(type=104, name="Comedy", text="comedy")]

        def explore(self, cat, count=10):
            return ([_sample_video("901")], True)

        def live_user_room(self, target):
            return LiveRoom(room_id="555", title="Live Show", status=2, viewer_count=42, owner=_sample_user(target))

        def iter_search_live(self, kw, amount=10):
            return iter([LiveRoom(room_id="555", title="Live Show", status=2, viewer_count=42, owner=_sample_user("host"))])

        def search_suggest(self, kw):
            return [SearchSuggestion(content=f"{kw} one"), SearchSuggestion(content=f"{kw} two")]

        def iter_user_playlists(self, user, amount=10):
            return iter([Playlist(id="777", name="My Mix", videoCount=3)])

        def iter_playlist_videos(self, mix_id, amount=10):
            return iter([_sample_video("701"), _sample_video("702")])

        def iter_user_posts(self, user, amount=10, page_size=30):
            return iter([_sample_video("701"), _sample_video("702")][:amount])

        def iter_user_followers(self, user, amount=20):
            return iter([_sample_user("fan1")])

        def iter_user_following(self, user, amount=20):
            return iter([_sample_user("idol1")])

        def iter_user_liked(self, user, amount=20):
            return iter([_sample_video("301")])

        def iter_user_reposts(self, user, amount=20):
            return iter([_sample_video("302")])

        def iter_user_saved(self, amount=20):
            return iter([_sample_video("303")])

        def following_feed(self, count=12):
            return [_sample_video("304")]

        def related(self, target, count=10):
            return [_sample_video("305")]

        def music_info(self, mid):
            return Music(id=mid, title="Hit Sound", authorName="DJ")

        def iter_music_videos(self, mid, amount=10):
            return iter([_sample_video("306")])

        def notifications(self):
            return {"notice_lists": [{"notice_list": [{"nid": "1", "type": 31, "create_time": 1797874809}]}]}

        def like(self, target):
            recorded_actions.append(("like", target))
            return {"status_code": 0}

        def unlike(self, target):
            recorded_actions.append(("unlike", target))
            return {"status_code": 0}

        def favorite(self, target):
            recorded_actions.append(("favorite", target))
            return {"status_code": 0}

        def follow(self, user, check=False):
            recorded_actions.append(("follow", user))
            return {"status_code": 0}

        def comment(self, target, text, reply_id=None):
            recorded_actions.append(("comment", target, text, reply_id))
            return {"status_code": 0}

        def delete_video(self, target):
            recorded_actions.append(("delete", target))
            return {"status_code": 0}

        def visibility(self, target, visibility):
            recorded_actions.append(("visibility", target, visibility))
            return {"status_code": 0}

        def upload(self, file, **kw):
            recorded_actions.append(("upload", file, kw["visibility"], kw["auto_tags"]))
            return {"status_code": 0}

        def direct_send(self, cid, text, conversation_short_id):
            recorded_actions.append(("dm_send", cid, text, conversation_short_id))
            return IMResponse(cmd=100, send_result=SendMessageResult(server_message_id=1))

        def direct_messages(self, cid, conversation_short_id, limit=20):
            return IMResponse(cmd=301, status_code=0, log_id="l2", body_raw=b"1234")

        def video_download(self, vid, folder=".", video=None, overwrite=True):
            p = Path(folder) / f"{vid}.mp4"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"ftyp" + b"0" * 100)
            return p

    monkeypatch.setattr(cli, "Client", _MockClient)

    def run(*argv: str):
        code = cli.main(list(argv))
        cap = capsys.readouterr()
        return code, cap.out, cap.err

    assert run("explore", "--categories", "--json")[0] == 0
    assert run("explore", "--category", "Comedy")[0] == 0
    assert run("live", "@host")[0] == 0
    assert run("live", "--search", "gaming")[0] == 0
    assert run("search", "cats", "--suggest")[0] == 0
    assert run("search", "gaming", "--live")[0] == 0
    assert run("playlist", "@zachking")[0] == 0
    assert run("playlist", "777")[0] == 0
    assert run("music", "7001", "--videos")[0] == 0
    assert run("followers", "khaby.lame")[0] == 0
    assert run("following", "khaby.lame")[0] == 0
    assert run("liked", "khaby.lame")[0] == 0
    assert run("reposts", "khaby.lame")[0] == 0
    assert run("saved")[0] == 0
    assert run("following-feed")[0] == 0
    assert run("related", "7001")[0] == 0
    assert run("notifications")[0] == 0

    assert run("like", "7001")[0] == 0
    assert run("like", "7001", "--undo")[0] == 0
    assert run("favorite", "7001")[0] == 0
    assert run("follow", "@khaby.lame")[0] == 0
    assert run("comment", "7001", "nice!", "--reply-to", "99")[0] == 0
    assert run("delete", "7001")[0] == 0
    assert run("visibility", "7001", "private")[0] == 0
    assert run("upload", "clip.mp4", "--caption", "#fyp", "--visibility", "private", "--auto-tags")[0] == 0
    assert run("dm", "send", "0:1:1:2", "hello", "--short-id", "42")[0] == 0
    assert run("dm", "read", "0:1:1:2", "--short-id", "42", "--json")[0] == 0

    assert ("like", "7001") in recorded_actions
    assert ("unlike", "7001") in recorded_actions
    assert ("follow", "khaby.lame") in recorded_actions
    assert ("comment", "7001", "nice!", "99") in recorded_actions
    assert ("visibility", "7001", 2) in recorded_actions
    assert ("upload", "clip.mp4", 2, True) in recorded_actions
    assert ("dm_send", "0:1:1:2", "hello", 42) in recorded_actions

    # Batch download with archive skips already-downloaded IDs on second run
    archive = tmp_path / "seen.txt"
    code1, out1, _ = run("download", "--user", "@khaby.lame", "--count", "2", "--out", "dl", "--archive", str(archive))
    assert code1 == 0
    assert out1.splitlines() == ["dl/701.mp4", "dl/702.mp4"]
    assert archive.read_text().splitlines() == ["701", "702"]

    code2, out2, _ = run("download", "--user", "@khaby.lame", "--count", "2", "--out", "dl", "--archive", str(archive))
    assert code2 == 0
    assert out2 == ""  # both IDs skipped from archive

    # Doctor command returns valid JSON report (pure-Python Signer works everywhere)
    code_doc, out_doc, _ = run("doctor", "--json")
    assert code_doc == 0
    doc = json.loads(out_doc)
    assert doc["signer_ok"] is True
