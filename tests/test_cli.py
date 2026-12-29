"""Unit tests for CLI formatting helpers and parser."""
from __future__ import annotations

from pathlib import Path

from tiktokrapi.cli import (
    _build_parser,
    _fmt_count,
    _fmt_duration,
    _fmt_size,
    _fmt_ts,
    _format_comment_card,
    _format_dm_card,
    _format_download_music,
    _format_download_photo,
    _format_download_video,
    _format_user_card,
    _format_user_header,
    _format_video_card,
    _format_video_detail,
    _Style,
    _truncate,
)
from tiktokrapi.im_proto import DirectMessage
from tiktokrapi.types import (
    Comment,
    Hashtag,
    Music,
    SubtitleInfo,
    User,
    UserStats,
    Video,
    VideoMeta,
    VideoStats,
)


def _sample_user(*, verified: bool = True, private: bool = False) -> User:
    return User(
        id="1",
        uniqueId="khaby.lame",
        nickname="Khabane lame",
        secUid="MS4wLjAB_test",
        verified=verified,
        privateAccount=private,
        signature="Se vuoi ridere sei nel posto giusto",
        stats=UserStats(
            followerCount=162_900_000,
            followingCount=83,
            heartCount=2_500_000_000,
            videoCount=1200,
        ),
    )


def _sample_video(*, is_photo: bool = False, desc: str = "Street food night in Lagos") -> Video:
    return Video(
        id="7668397906239425813",
        desc=desc,
        createTime=1785369600,
        author=_sample_user(verified=False),
        music=Music(id="7001", title="Original Sound", authorName="DJ Test", duration=32),
        video=VideoMeta(
            width=1080,
            height=1920,
            duration=0 if is_photo else 63,
            subtitles=[SubtitleInfo(LanguageCodeName="eng-US", Url="https://sub/en.vtt")],
        ),
        stats=VideoStats(
            playCount=2_100_000,
            diggCount=334_500,
            commentCount=2_100,
            shareCount=4_200,
            collectCount=12_300,
        ),
        hashtags=[Hashtag(id="1", hashtagName="streetfood"), Hashtag(id="2", hashtagName="lagos")],
        images=["https://img/1.jpg", "https://img/2.jpg", "https://img/3.jpg"] if is_photo else [],
        image_title="Photo carousel title" if is_photo else "",
    )


def test_format_helpers():
    assert _fmt_count(None) == "?"
    assert _fmt_count(78) == "78"
    assert _fmt_count(105_000) == "105K"
    assert _fmt_count(1_800) == "1.8K"
    assert _fmt_count(2_100_000) == "2.1M"
    assert _fmt_count(2_500_000_000) == "2.5B"
    assert _fmt_count(134_440_200_000_000) == "134.4T"
    assert _fmt_duration(None) is None
    assert _fmt_duration(0) is None
    assert _fmt_duration(25) == "25s"
    assert _fmt_duration(63) == "1m 03s"
    assert _fmt_size(512) == "512 B"
    assert _fmt_size(2048) == "2.0 KB"
    assert _fmt_size(5 * 1024 * 1024) == "5.00 MB"
    assert _fmt_ts(0) == "unknown date"
    assert _fmt_ts(1785369600) == "2026-07-30"
    assert _fmt_ts(1785369600000, with_time=True) == "2026-07-30 00:00"


def test_truncate_word_boundary_and_long_token():
    assert _truncate("hello   world", 30) == "hello world"
    out = _truncate("What 10k can buy for you in a nigeria market #streetfood", 32)
    assert out.endswith("…")
    assert len(out) <= 32
    assert not out.endswith(" …")

    punct = _truncate("Try @adobefirefly for free today. And more text here", 35)
    assert not punct.endswith(".…")
    assert punct.endswith("…")

    long_tags = "#one#two#three#four#five#six#seven#eight"
    cut = _truncate(long_tags, 20)
    assert len(cut) == 20
    assert cut.endswith("…")


def test_video_card_alignment_and_photo_mode():
    plain = _Style(enabled=False)
    v = _sample_video()
    card1 = _format_video_card(v, 1, index_width=2, show_author=True, style=plain, max_width=90)
    card10 = _format_video_card(v, 10, index_width=2, show_author=True, style=plain, max_width=90)

    lines1 = card1.splitlines()
    lines10 = card10.splitlines()
    assert lines1[0].startswith(" 1. @khaby.lame")
    assert lines10[0].startswith("10. @khaby.lame")
    assert lines1[1].index("Street") == lines10[1].index("Street") == 4
    assert "1m 03s" in lines1[0]
    assert "2.1M views" in lines1[2]
    assert "4.2K shares" in lines1[2]
    assert lines1[3].strip() == v.url
    assert "\033[" not in card1

    photo = _sample_video(is_photo=True, desc="")
    pcard = _format_video_card(photo, 1, index_width=1, show_author=True, style=plain, max_width=90)
    assert "photo (3 slides)" in pcard
    assert "Photo carousel title" in pcard
    assert "dur=?" not in pcard

    photo_empty = _sample_video(is_photo=True, desc="")
    photo_empty.image_title = ""
    ecard = _format_video_card(photo_empty, 1, index_width=1, show_author=False, style=plain, max_width=90)
    assert "(no caption)" in ecard
    assert "@khaby.lame" not in ecard.splitlines()[0]


def test_video_detail_and_comment_and_dm_cards():
    plain = _Style(enabled=False)
    v = _sample_video()
    detail = _format_video_detail(v, plain, 90)
    assert "1080×1920" in detail
    assert "12.3K saves" in detail
    assert "Original Sound — DJ Test (7001)" in detail
    assert "#streetfood #lagos" in detail
    assert "eng-US" in detail
    assert v.url in detail

    cm = Comment(
        cid="101",
        text="This had me crying laughing",
        aweme_id=v.id,
        create_time=1785369600,
        digg_count=1250,
        reply_comment_total=2,
        user=_sample_user(verified=True),
    )
    rep = Comment(
        cid="102",
        text="Same here bro",
        aweme_id=v.id,
        create_time=1785369700,
        digg_count=15,
        reply_comment_total=0,
        user=_sample_user(verified=False),
    )
    ccard = _format_comment_card(cm, 1, index_width=2, replies=[rep], style=plain, max_width=90)
    assert ccard.splitlines()[0].startswith(" 1. @khaby.lame ✓")
    assert "1.2K likes" in ccard or "1.3K likes" in ccard
    assert "2 replies" in ccard
    assert "↳ @khaby.lame  Same here bro  (15 likes)" in ccard

    dm = DirectMessage(
        conversation_id="0:1:111:222",
        sender=111,
        content='{"text":"Yo check this clip"}',
        create_time=1785369600000,
    )
    dcard = _format_dm_card(dm, 1, index_width=1, style=plain, max_width=90)
    assert "uid:111" in dcard
    assert "2026-07-30 00:00" in dcard
    assert "Yo check this clip" in dcard


def test_download_formatters(tmp_path: Path):
    plain = _Style(enabled=False)
    v = _sample_video()
    mp4 = tmp_path / "7668397906239425813.mp4"
    mp4.write_bytes(b"\x00" * 4096)
    vd = _format_download_video(v, mp4, plain, 90)
    assert "Saved video" in vd
    assert "4.0 KB" in vd
    assert "1080×1920" in vd
    assert str(mp4) in vd

    pdir = tmp_path / "carousel"
    pdir.mkdir()
    s1 = pdir / "01.jpg"
    s2 = pdir / "02.jpg"
    aud = pdir / "audio.mp3"
    s1.write_bytes(b"a" * 1024)
    s2.write_bytes(b"b" * 2048)
    aud.write_bytes(b"c" * 3072)
    pd = _format_download_photo(v, [s1, s2, aud], include_audio=True, style=plain, width=90)
    assert "2 slides + audio" in pd
    assert "6.0 KB total" in pd
    assert "01.jpg" in pd
    assert "audio.mp3" in pd

    mp3 = tmp_path / "7001.mp3"
    mp3.write_bytes(b"m" * 2048)
    assert v.music is not None
    md = _format_download_music(v.music, mp3, plain, 90)
    assert "Saved sound" in md
    assert "Original Sound" in md
    assert "DJ Test" in md
    assert "32s" in md


def test_user_header_card_and_ansi_color():
    u = _sample_user(verified=True, private=True)
    plain = _Style(enabled=False)
    hdr = _format_user_header(u, plain, 90)
    assert "@khaby.lame ✓  Khabane lame  [private]" in hdr
    assert "162.9M followers" in hdr
    assert "2.5B likes" in hdr
    assert u.url in hdr

    card = _format_user_card(u, 1, index_width=2, style=plain, max_width=90)
    assert card.splitlines()[0].startswith(" 1. @khaby.lame ✓")
    assert "162.9M followers" in card

    colored = _Style(enabled=True)
    chdr = _format_user_header(u, colored, 90)
    assert "\033[" in chdr


def test_parser_supports_all_commands():
    parser = _build_parser()
    assert parser.parse_args(["me", "--json"]).as_json is True
    assert parser.parse_args(["video", "12345", "--json"]).target == "12345"
    cmts = parser.parse_args(["comments", "12345", "--count", "5", "--replies"])
    assert cmts.count == 5 and cmts.replies is True
    assert parser.parse_args(["hashtag", "#fyp", "--count", "3"]).tag == "#fyp"
    assert parser.parse_args(["fyp", "--count", "4"]).count == 4
    assert parser.parse_args(["inbox", "--limit", "10", "--json"]).limit == 10
    assert parser.parse_args(["--no-color", "search", "food"]).no_color is True
    assert parser.parse_args(["login"]).login_method is None
    assert parser.parse_args(["login", "qr", "--timeout", "60"]).timeout == 60.0
    assert parser.parse_args(["login", "password", "me@x.com", "--method", "http"]).method == "http"
    assert parser.parse_args(["login", "email", "me@x.com"]).email == "me@x.com"
    assert parser.parse_args(["login", "session", "sid123"]).sessionid == "sid123"
    assert parser.parse_args(["login", "cdp", "--cdp-url", "http://127.0.0.1:9333"]).cdp_url == "http://127.0.0.1:9333"
    assert parser.parse_args(["login-qr"]).command == "login-qr"


def test_login_interactive_picker_and_auto_save(monkeypatch, tmp_path, capsys):
    from tiktokrapi import cli

    saved_calls: list[tuple[str, str]] = []

    class FakeClient:
        def __init__(self, proxy=None):
            self.proxy = proxy

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def login_qr(self, *, on_qr=None, on_status=None, timeout=180.0):
            if on_status:
                on_status("new")
                on_status("new")
                on_status("scanned")
                on_status("confirmed")
            return {"status": "confirmed"}

        def login_by_sessionid(self, sid: str):
            saved_calls.append(("sessionid", sid))
            return {"message": "success"}

        def dump_settings(self, path):
            p = Path(path)
            p.write_text('{"cookies":{"sessionid":"abc"}}')
            saved_calls.append(("dump", str(p)))
            return p

        def account_info(self):
            return {"data": {"username": "tester"}}

    monkeypatch.setattr(cli, "Client", FakeClient)

    # Interactive menu -> select 1 (QR) -> auto-saves to target path
    out1 = tmp_path / "qr_settings.json"
    inputs = iter(["1"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))
    rc = cli.main(["--no-color", "--settings", str(out1), "login"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "session saves automatically" in out
    assert "[recommended]" in out
    assert "[waiting]" in out
    assert out.count("[waiting]") == 1
    assert "Logged in as @tester" in out
    assert out1.exists()

    # Direct shortcut: `tiktokrapi login qr --save <path>` skips menu
    out2 = tmp_path / "direct_qr.json"
    rc2 = cli.main(["--no-color", "login", "qr", "--save", str(out2)])
    assert rc2 == 0
    assert out2.exists()

    # Direct shortcut: `tiktokrapi login session` prompts masked & auto-saves
    out3 = tmp_path / "sid_settings.json"
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt="": "my_secret_sid")
    rc3 = cli.main(["--no-color", "login", "session", "--save", str(out3)])
    assert rc3 == 0
    assert ("sessionid", "my_secret_sid") in saved_calls
    assert out3.exists()


def test_main_handles_tiktok_error_cleanly(monkeypatch, capsys):
    from tiktokrapi import cli, exceptions

    def _boom(_args, _style, _width):
        raise exceptions.NotFound("video 123 has no subtitles")

    monkeypatch.setattr(cli, "_run", _boom)
    rc = cli.main(["--no-color", "transcript", "123"])
    captured = capsys.readouterr()
    assert rc == 1
    assert "error: video 123 has no subtitles" in captured.err
