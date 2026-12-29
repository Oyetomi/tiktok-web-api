"""Changes to your own account, and photo posts. The fake server records exactly what would be sent."""
from __future__ import annotations

import asyncio
import json
import struct
import zlib
from urllib.parse import parse_qs, urlsplit

import pytest

from tiktokrapi import AsyncClient, Client, cli, exceptions
from tiktokrapi._images import image_info
from tiktokrapi._ui import UI
from tiktokrapi.types import Music

SEC_UID = "MS4wLjABAAAA_x"


def png(width=3, height=2) -> bytes:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\0" + b"\x80" * (3 * width) for _ in range(height))
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def jpeg(width, height, orientation=None, order=">") -> bytes:
    def segment(marker, data):
        return bytes([0xFF, marker]) + struct.pack(">H", len(data) + 2) + data

    exif = b""
    if orientation:
        tiff = (b"MM\0*" if order == ">" else b"II*\0") + struct.pack(f"{order}IH", 8, 1)
        tiff += struct.pack(f"{order}HHIHH", 0x0112, 3, 1, orientation, 0) + b"\0" * 4
        exif = segment(0xE1, b"Exif\0\0" + tiff)
    frame = struct.pack(">BHHB", 8, height, width, 3) + b"\0" * 9
    return b"\xff\xd8" + segment(0xE0, b"JFIF\0" + b"\0" * 9) + exif + segment(0xC4, b"\0" * 20) + segment(0xC0, frame)


def webp(kind: bytes, body: bytes) -> bytes:
    return b"RIFF" + b"\0" * 4 + b"WEBP" + kind + b"\0" * 4 + body


class FakeSigner:
    ua = "UA"

    def __init__(self):
        self.bodies = []

    def sign(self, url, body="", **_):
        self.bodies.append(body)
        return url

    def close(self):
        pass


class Resp:
    headers: dict[str, str] = {}
    cookies = None

    def __init__(self, data, status_code=200):
        self.data, self.status_code = data, status_code
        self.text = json.dumps(data)
        self.content = self.text.encode()

    def json(self):
        return self.data


class TikTok:
    """Answers like TikTok would, and records every request."""

    def __init__(self, **replies):
        self.replies, self.sent, self.stored = replies, [], 0

    def answer(self, method, url, data=None, headers=None, **_):
        parts = urlsplit(url)
        query = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        name = query.get("Action") or parts.path
        self.sent.append((method, name, query, data, headers or {}))
        if name in self.replies:
            reply = self.replies[name]
            reply = reply.pop(0) if isinstance(reply, list) else reply
            return reply if isinstance(reply, Resp) else Resp(reply)
        if name == "/api/v1/video/upload/auth/":
            keys = {"access_key_id": "video", "secret_acess_key": "s", "session_token": "t"}
            return Resp({"video_token_v5": keys, "image_token_v5": {**keys, "access_key_id": "image"}})
        if name == "ApplyImageUpload":
            self.stored += 1
            return Resp({"Result": {"UploadAddress": {
                "UploadHosts": ["store.example"], "SessionKey": f"key{self.stored}",
                "StoreInfos": [{"StoreUri": f"photos/{self.stored}", "Auth": f"permit{self.stored}"}]}}})
        if name == "CommitImageUpload":
            return Resp({"Result": {"Results": [{"Uri": "uri-" + json.loads(data)["SessionKey"], "UriStatus": 2000}]}})
        return Resp({"status_code": 0})

    def only(self, name):
        found = [s for s in self.sent if s[1] == name]
        assert len(found) == 1, [s[1] for s in self.sent]
        return found[0]


def call(kind, server, action):
    signer = FakeSigner()
    options = {"signer": signer, "warmup": False, "cookies": {"sessionid": "x", "tt_csrf_token": "tok"}}
    if kind == "sync":
        cl = Client(**options)
        cl.http.session.request = server.answer
        return action(cl), signer

    async def run():
        cl = AsyncClient(**options)

        async def answer(*args, **kwargs):
            return server.answer(*args, **kwargs)

        cl.http.session.request = answer
        return await action(cl)

    return asyncio.run(run()), signer


both_clients = pytest.mark.parametrize("kind", ["sync", "async"])


# --- image sizes ----------------------------------------------------------------------------


@pytest.mark.parametrize(("data", "expected"), [
    (png(1080, 1920), ("image/png", 1080, 1920)),
    (jpeg(4032, 3024), ("image/jpeg", 4032, 3024)),
    (jpeg(4032, 3024, orientation=6), ("image/jpeg", 3024, 4032)),
    (jpeg(4032, 3024, orientation=8, order="<"), ("image/jpeg", 3024, 4032)),
    (jpeg(4032, 3024, orientation=3), ("image/jpeg", 4032, 3024)),
    (webp(b"VP8X", b"\0" * 4 + (799).to_bytes(3, "little") + (599).to_bytes(3, "little")), ("image/webp", 800, 600)),
    (webp(b"VP8L", b"\x2f" + (799 | 599 << 14).to_bytes(4, "little")), ("image/webp", 800, 600)),
    (webp(b"VP8 ", b"\0" * 3 + b"\x9d\x01\x2a" + struct.pack("<HH", 800, 600)), ("image/webp", 800, 600)),
])
def test_image_size_as_displayed(data, expected):
    assert image_info(data) == expected


@pytest.mark.parametrize("data", [b"", b"GIF89a....", b"\xff\xd8\xff", png()[:18], b"<html>", png(0, 5)])
def test_other_files_are_refused(data):
    with pytest.raises(ValueError):
        image_info(data)


# --- privacy --------------------------------------------------------------------


@both_clients
@pytest.mark.parametrize("private", [True, False])
def test_private_switch(kind, private):
    server = TikTok()
    call(kind, server, lambda cl: cl.set_private(private))
    method, _, query, body, _ = server.only("/api/privacy/user/settings/update/v1")
    assert (method, query["field"], query["value"]) == ("POST", "private_account", str(int(private)))
    assert parse_qs(body)["value"] == [str(int(private))]


# --- blocks and follow requests -------------------------------------------------------------


@both_clients
def test_block_and_unblock(kind):
    for name, flag in (("block", "1"), ("unblock", "0")):
        server = TikTok()
        call(kind, server, lambda cl, name=name: getattr(cl, name)(SEC_UID))
        method, _, query, _, headers = server.only("/api/user/block/")
        assert (method, query["sec_user_id"], query["block_type"], query["source"]) == ("POST", SEC_UID, flag, "3")
        assert headers["tt-csrf-token"] == "tok"


@both_clients
def test_answering_follow_requests(kind):
    for name, path in (("accept_follow_request", "approve"), ("decline_follow_request", "reject")):
        server = TikTok()
        call(kind, server, lambda cl, name=name: getattr(cl, name)("42"))
        method, _, query, _, _ = server.only(f"/api/commit/follow/request/{path}/")
        assert (method, query["from_user_id"], query["from"]) == ("POST", "42", "33")


@both_clients
def test_a_rejected_change_can_raise(kind):
    server = TikTok(**{"/api/user/block/": {"status_code": 7, "status_msg": "no"}})
    with pytest.raises(exceptions.ActionBlocked):
        call(kind, server, lambda cl: cl.block(SEC_UID, check=True))


# --- photo posts ----------------------------------------------------------------------------


@pytest.fixture
def photos(tmp_path):
    files = [tmp_path / "a.png", tmp_path / "b.jpg"]
    files[0].write_bytes(png(1080, 1920))
    files[1].write_bytes(jpeg(4032, 3024, orientation=6))
    return files


def published(server):
    return json.loads(server.only("/tiktok/web/project/post/v1/")[3])


def test_photo_post(photos):
    server, steps = TikTok(), []
    sound = Music(id="7", title="Song", authorName="Ann", playUrl="https://m/7.mp3", duration=30)
    call("sync", server, lambda cl: cl.photo_upload(
        photos, "Hello #lagos", title="Trip", cover=1, music=sound, auto_tags=True, visibility=2,
        allow_comment=False, progress_callback=lambda done, total: steps.append((done, total))))
    post = published(server)
    single, common = post["single_post_req_list"][0], post["feature_common_info_list"][0]
    content, info = single["image_post_content"], single["single_post_feature_info"]
    assert (post["post_common_info"]["post_type"], single["aweme_type"]) == (4, 150)
    assert [(p["uri"], p["width_px"], p["height_px"]) for p in content["images"]] == [
        ("uri-key1", 1080, 1920), ("uri-key2", 3024, 4032)]
    assert content["cover"] == content["images"][1]
    assert content["title"] == "Trip"
    assert (info["text"], info["text_extra"][0]["hashtag_name"]) == ("Hello #lagos", "lagos")
    assert (info["music_info"]["music_id_string"], info["music_info"]["music_end_time"]) == ("7", 30)
    assert common["privacy_setting_info"]["visibility_type"] == 1  # TikTok's number for "only you"
    assert common["privacy_setting_info"]["allow_comment"] == 0
    assert "schedule_time" not in common
    assert steps == [(1, 2), (2, 2)]


# TikTok uses one set of numbers when publishing and another when changing a post
PRIVACY = pytest.mark.parametrize(
    ("ours", "publishing", "changing"), [(0, 0, 1), (1, 2, 3), (2, 1, 2)], ids=["public", "friends", "private"])


@PRIVACY
def test_posts_get_the_privacy_that_was_asked_for(photos, ours, publishing, changing):
    server = TikTok()
    call("sync", server, lambda cl: cl.photo_upload(photos[:1], visibility=ours))
    info = published(server)["feature_common_info_list"][0]["privacy_setting_info"]
    assert info["visibility_type"] == publishing


@both_clients
@PRIVACY
def test_changing_the_privacy_of_a_post(kind, ours, publishing, changing):
    server = TikTok()
    call(kind, server, lambda cl: cl.visibility("7001", visibility=ours))
    assert server.only("/api/aweme/modify/visibility/")[2]["type"] == str(changing)


@both_clients
def test_an_unknown_privacy_is_refused(kind):
    server = TikTok()
    with pytest.raises(ValueError, match="visibility must be"):
        call(kind, server, lambda cl: cl.visibility("7001", visibility=3))
    assert server.sent == []


def test_photos_are_stored_with_their_own_permit_and_checksum(photos):
    server = TikTok()
    call("sync", server, lambda cl: cl.photo_upload(photos))
    puts = [s for s in server.sent if s[1].startswith("/upload/v1/")]
    assert [(p[1], p[3], p[4]["Authorization"]) for p in puts] == [
        ("/upload/v1/photos/1", photos[0].read_bytes(), "permit1"),
        ("/upload/v1/photos/2", photos[1].read_bytes(), "permit2")]
    assert puts[0][4]["Content-CRC32"] == f"{zlib.crc32(photos[0].read_bytes()):08x}"
    applied = [s for s in server.sent if s[1] == "ApplyImageUpload"]
    assert applied[0][2]["ServiceId"] == "photomode"
    assert "Credential=image/" in applied[0][4]["Authorization"]
    assert "/imagex/aws4_request" in applied[0][4]["Authorization"]
    assert "music_info" not in published(server)["single_post_req_list"][0]["single_post_feature_info"]


def test_one_photo_can_be_passed_on_its_own(photos):
    server = TikTok()
    call("sync", server, lambda cl: cl.photo_upload(str(photos[0])))
    assert len(published(server)["single_post_req_list"][0]["image_post_content"]["images"]) == 1


def test_a_photo_that_fails_once_is_sent_again(photos, monkeypatch):
    monkeypatch.setattr("tiktokrapi.mixins.upload.time.sleep", lambda _: None)
    server = TikTok(**{"/upload/v1/photos/1": [Resp({}, 503), Resp({})]})
    call("sync", server, lambda cl: cl.photo_upload(photos[:1]))
    assert published(server)


def test_nothing_is_published_when_a_photo_cannot_be_stored(photos, monkeypatch):
    monkeypatch.setattr("tiktokrapi.mixins.upload.time.sleep", lambda _: None)
    server = TikTok(**{"/upload/v1/photos/2": Resp({}, 503)})
    with pytest.raises(exceptions.UploadError, match="503"):
        call("sync", server, lambda cl: cl.photo_upload(photos))
    assert "/tiktok/web/project/post/v1/" not in [s[1] for s in server.sent]


def test_bad_photo_posts_are_refused_before_sending(photos, tmp_path):
    text = tmp_path / "notes.png"
    text.write_text("not a picture")
    server = TikTok()
    for images, options, message in (
        ([], {}, "1 to 35"),
        ([photos[0]] * 36, {}, "1 to 35"),
        ([photos[0], text], {}, "notes.png"),
        ([tmp_path / "gone.png"], {}, "not found"),
        (photos, {"cover": 2}, "cover"),
        (photos, {"caption": "x" * 2201}, "2200"),
        (photos, {"schedule_time": 1000, "visibility": 2}, "private"),
        (photos, {"visibility": 3}, "visibility must be"),
    ):
        with pytest.raises(exceptions.UploadError, match=message):
            call("sync", server, lambda cl, i=images, o=options: cl.photo_upload(i, **o))
    assert server.sent == []


def test_photo_post_from_the_async_client(photos, monkeypatch):
    server = TikTok()
    monkeypatch.setattr("tiktokrapi.http.HttpClient.raw_request",
                        lambda self, method, url, **kw: server.answer(method, url, **kw))
    monkeypatch.setattr("tiktokrapi.http.HttpClient._send_once",
                        lambda self, method, url, headers, body: server.answer(method, url, data=body, headers=headers))
    call("async", server, lambda cl: cl.photo_upload(photos, "Hi"))
    assert published(server)["post_common_info"]["post_type"] == 4


# --- command line ---------------------------------------------------------------------------


@pytest.fixture
def run(monkeypatch, tmp_path, capsys):
    calls = []

    class FakeClient:
        http = type("Http", (), {"is_logged_in": True})()
        reply = {"status_code": 0}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def __getattr__(self, name):
            def record(*args, **kwargs):
                calls.append((name, args, kwargs))
                return self.reply
            return record

    client = FakeClient()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_open_client", lambda args: client)
    monkeypatch.setattr(UI, "detect", classmethod(lambda cls, no_color=False: UI(width=100)))

    def go(*argv):
        calls.clear()
        try:
            code = cli.main(list(argv)) or 0
        except SystemExit as exc:
            code = exc.code or 0
        out = capsys.readouterr()
        return code, out.out, out.err, list(calls)

    go.client = client
    return go


def test_block_command(run):
    assert run("block", "@spam")[1:] == ("✓ Blocked @spam\n", "", [("block", ("spam",), {})])
    assert run("block", "spam", "--undo")[3] == [("unblock", ("spam",), {})]


def test_privacy_command(run):
    assert run("privacy", "private")[1:] == ("✓ Your account is now private\n", "", [("set_private", (True,), {})])
    assert run("privacy", "public")[3] == [("set_private", (False,), {})]
    assert run("privacy")[0] != 0


def test_answering_requests_from_the_command_line(run):
    assert run("follow-requests", "--accept", "@ann")[3] == [("accept_follow_request", ("ann",), {})]
    code, out, _, calls = run("follow-requests", "--decline", "bob")
    assert (code, out, calls) == (0, "✓ Declined @bob\n", [("decline_follow_request", ("bob",), {})])


def test_upload_chooses_photos_or_video(run):
    code, out, _, calls = run("upload", "a.JPG", "b.png", "--caption", "Hi", "--cover", "2", "--sound", "7")
    (name, args, options), = calls
    assert (code, out, name, args) == (0, "✓ Published 2 photos\n", "photo_upload", (["a.JPG", "b.png"],))
    assert (options["caption"], options["cover"], options["music"]) == ("Hi", 1, "7")
    assert run("upload", "clip.mp4")[3][0][:2] == ("upload", ("clip.mp4",))
    for argv in (("a.png", "clip.mp4"), ("one.mp4", "two.mp4"), ("clip.mp4", "--title", "x")):
        code, _, _, calls = run("upload", *argv)
        assert code != 0 and calls == []


def test_a_rejected_change_fails_the_command(run):
    run.client.reply = {"status_code": 9, "status_msg": "Too many changes"}
    for argv in (("block", "spam"), ("privacy", "private"), ("follow-requests", "--accept", "ann")):
        code, out, err, _ = run(*argv)
        assert code == 1 and "✓" not in out and "Too many changes" in err
