"""CLI tests: parsing, output layout, piping, login flow, and error messages."""
from __future__ import annotations

import json
import struct
import time
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from curl_cffi import CurlError

from tiktokrapi import _ui, cli, exceptions
from tiktokrapi._ui import UI
from tiktokrapi.endpoints.users import build_notifications
from tiktokrapi.im_proto import (
    ConversationCoreInfo,
    ConversationInfo,
    ConversationListPage,
    DirectMessage,
    IMInboxPage,
    IMResponse,
)
from tiktokrapi.types import (
    Comment,
    ExploreCategory,
    Hashtag,
    Music,
    SubtitleInfo,
    User,
    UserStats,
    Video,
    VideoMeta,
    VideoStats,
)

PLAIN = UI(width=100)
NOW = int(time.time())


def make_user(name: str = "khaby.lame", **extra) -> User:
    return User(**{
        "id": "1", "uniqueId": name, "nickname": "Khabane lame", "secUid": "MS4wLjAB_test", "verified": True,
        "signature": "Alhamdulillah\nIf u wanna laugh",
        "stats": UserStats(followerCount=162_900_000, followingCount=83, heartCount=2_500_000_000, videoCount=1200),
        **extra,
    })


def make_video(**extra) -> Video:
    return Video(**{
        "id": "7668397906239425813", "desc": "Street food night in Lagos", "createTime": NOW - 3 * 86400,
        "author": make_user(),
        "music": Music(id="7001", title="Original Sound", authorName="DJ Test", duration=32, playUrl="https://m/1.mp3"),
        "video": VideoMeta(width=1080, height=1920, duration=63,
                           subtitles=[SubtitleInfo(LanguageCodeName="eng-US", Url="https://sub/en.vtt")]),
        "stats": VideoStats(playCount=2_100_000, diggCount=334_500, commentCount=2_100, shareCount=4_200,
                            collectCount=12_300),
        "hashtags": [Hashtag(id="1", hashtagName="streetfood"), Hashtag(id="2", hashtagName="lagos")],
        **extra,
    })


def make_photo(**extra) -> Video:
    return make_video(images=["https://i/1.jpg", "https://i/2.jpg"], image_title="Photo dump", desc="", **extra)


class FakeHttp:
    is_logged_in = True


class FakeClient:
    """Stands in for `Client`; override attributes per test."""

    video = make_video()
    http = FakeHttp()

    def __init__(self, proxy=None, delay_range=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def user_detail(self, unique_id):
        return make_user(unique_id)

    def iter_user_posts(self, _sec_uid, amount, page_size):
        return iter([self.video] * amount)

    def iter_search_videos(self, _words, amount):
        return iter([self.video] * amount)

    def video_info(self, _target):
        return self.video

    def video_download(self, video_id, folder, video):
        path = Path(folder) / f"{video_id}.mp4"
        path.write_bytes(b"0" * 4096)
        return path


@pytest.fixture
def run(monkeypatch, tmp_path, capsys):
    """Run the CLI in an empty folder and return `(exit_code, stdout, stderr)`."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "Client", FakeClient)

    def _run(*argv: str, tty: bool = False):
        if tty:
            monkeypatch.setattr(UI, "detect", classmethod(lambda cls, no_color=False: UI(tty=True, width=100)))
        code = cli.main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return _run


# --- values and text ------------------------------------------------------------------------


@pytest.mark.parametrize(("n", "text"), [
    (None, "–"), (0, "0"), (999, "999"), (1000, "1K"), (1_800, "1.8K"), (105_000, "105K"), (999_940, "999.9K"),
    (999_960, "1M"), (2_100_000, "2.1M"), (2_500_000_000, "2.5B"), (134_440_200_000_000, "134.4T"),
])
def test_count(n, text):
    assert _ui.count(n) == text


def test_duration_and_file_size():
    assert [_ui.duration(s) for s in (None, 0, 9, 63, 3725)] == ["", "", "0:09", "1:03", "1:02:05"]
    assert [_ui.file_size(n) for n in (512, 2048, 5 * 1024 * 1024)] == ["512 B", "2 KB", "5.0 MB"]


def test_age_accepts_seconds_and_milliseconds():
    now = datetime(2026, 12, 29, tzinfo=timezone.utc)
    steps = {"now": 5, "5m": 300, "3h": 3 * 3600, "12d": 12 * 86400, "4mo": 125 * 86400, "2y": 800 * 86400}
    for text, seconds in steps.items():
        ts = int((now - timedelta(seconds=seconds)).timestamp())
        assert _ui.age(ts, now) == _ui.age(ts * 1000, now) == text
    assert _ui.age(0) == "–"


def test_cell_width_handles_wide_and_joined_characters():
    assert _ui.cell_width("abc") == 3
    assert _ui.cell_width("東京") == 4
    assert _ui.cell_width("é") == _ui.cell_width("e\u0301") == 1
    for emoji in ("🔥", "❤️", "👍🏾", "🇳🇬", "👨‍👩‍👧‍👦"):
        assert _ui.cell_width(emoji) == 2, emoji
    assert _ui.cell_width("🇳🇬🇯🇵") == 4


def test_truncate_and_wrap_never_exceed_the_width():
    samples = ["What 10k can buy for you in a nigeria market #streetfood", "東京で一番うまいラーメンを食べてきた🍜",
               "#one#two#three#four#five#six#seven", "👨‍👩‍👧‍👦 family 🇳🇬🇯🇵 dinner"]
    for text in samples:
        for width in (4, 11, 20, 33):
            assert _ui.cell_width(_ui.truncate(text, width)) <= width
            lines = _ui.wrap(text, width)
            assert all(_ui.cell_width(line) <= width for line in lines)
            assert "".join(lines).replace(" ", "") == text.replace(" ", "")
    assert _ui.truncate("hello world", 30) == "hello world"
    assert _ui.truncate("Try this today. And more text here", 18) == "Try this today…"


def test_text_from_tiktok_cannot_control_the_terminal(capsys):
    nasty = "safe\x1b]0;owned\x07 \x1b[2Jtext\u202egnp.exe\r\nnext\x9b31m"
    assert _ui.clean(nasty) == "safe]0;owned [2Jtextgnp.exe next31m"
    author = make_user(nickname=nasty)
    cli.show_videos(PLAIN, "t", "", [make_video(desc=nasty, author=author)])
    cli.show_video(PLAIN, make_video(desc=nasty, author=author, music=Music(id="1", title=nasty)))
    cli.show_profile(PLAIN, make_user(nickname=nasty, signature=nasty))
    cli.show_comments(PLAIN, [Comment(cid="1", text=nasty, aweme_id="1", user=author)], {})
    cli.show_inbox(PLAIN, [DirectMessage(sender=5, content=json.dumps({"text": nasty}), create_time=NOW)], "")
    out = capsys.readouterr().out
    assert not {"\x1b", "\x07", "\x9b", "\r", "\u202e"} & set(out)


# --- layout ---------------------------------------------------------------------------------


def test_video_table_lines_up(capsys):
    videos = [make_video(), make_video(desc="東京ラーメン🍜 " * 12), make_photo()] + [make_video(desc="")] * 8
    cli.show_videos(PLAIN, "Results", "11 videos", videos)
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1 + 2 * len(videos)  # heading, then two lines per video
    assert lines[0].split() == ["Results", "11", "videos", "Views", "Likes", "Comments", "Posted", "Length"]
    assert {_ui.cell_width(line) for line in (lines[0], *lines[1::2])} == {100}
    assert lines[1].split()[-5:] == ["2.1M", "334.5K", "2.1K", "3d", "1:03"]
    assert lines[2].strip() == f"@khaby.lame  {videos[0].url}"
    assert "Photo dump" in lines[5] and lines[5].endswith("2 pics")
    assert "No caption" in lines[7]


@pytest.mark.parametrize("width", [40, 60, 80, 120])
def test_nothing_wraps_on_any_terminal_width(width, capsys):
    ui = UI(tty=True, width=width)
    videos = [make_video(desc="A long caption that keeps going " * 5), make_video(author=make_user("a" * 24))]
    cli.show_videos(ui, "Results", "2 videos", videos)
    cli.show_users(ui, "Accounts", "2", [make_user(), make_user("b" * 24)])
    cli.show_video(ui, videos[0])
    out = _strip_ansi(capsys.readouterr().out)
    assert max(_ui.cell_width(line) for line in out.splitlines()) <= width
    assert "Views" in out


def test_links_shorten_together_and_are_never_cut():
    long, short = "https://www.tiktok.com/@somebody/video/123456789", "https://www.tiktok.com/@x/video/1"
    items = [(long, "123456789", 45), (short, "1", 45)]
    assert UI(tty=True).links(items) == ["tiktok.com/@somebody/video/123456789", "tiktok.com/@x/video/1"]
    assert UI(tty=True).links([(u, alt, 12) for u, alt, _ in items]) == ["123456789", "1"]
    assert UI().links([(u, alt, 12) for u, alt, _ in items]) == [long, short]  # piped: always complete
    assert UI(tty=True, color=True).links(items)[1].startswith(f"\033]8;;{short}\033\\")


def test_video_details(capsys):
    cli.show_video(PLAIN, make_video())
    out = capsys.readouterr().out
    assert "Khabane lame ✓  @khaby.lame" in out
    assert "(3d ago) · 1:03 · 1080×1920" in out
    assert "2.1M" in out and "12.3K" in out and "saves" in out
    assert "Original Sound – DJ Test  7001" in out
    assert "#streetfood #lagos" in out
    assert "eng-US" in out
    cli.show_video(PLAIN, make_video(desc="Dinner #streetfood #Lagos"))
    assert "Tags" not in capsys.readouterr().out  # already in the caption


def test_profile(capsys):
    cli.show_profile(PLAIN, make_user(privateAccount=True))
    out = capsys.readouterr().out
    assert out.startswith("Khabane lame ✓\n@khaby.lame · Private account\n")
    assert "162.9M      83          2.5B    1.2K\nfollowers   following   likes   videos\n" in out
    assert out.endswith("\nAlhamdulillah\nIf u wanna laugh\n")


def test_comments_and_replies(capsys):
    def comment(cid, text, **extra):
        return Comment(cid=cid, text=text, aweme_id="1", create_time=NOW - 7200, user=make_user(), **extra)

    comments = [comment("1", "So funny", digg_count=1250, reply_comment_total=4), comment("2", "")]
    cli.show_comments(PLAIN, comments, {"1": [comment("3", "Same here", digg_count=1)]})
    assert capsys.readouterr().out == (
        "@khaby.lame ✓  2h · 1.2K likes · 4 replies\nSo funny\n"
        "  │ @khaby.lame  1 like\n  │ Same here\n  │ 3 more replies\n"
        "\n@khaby.lame ✓  2h\nSticker or image\n"
    )


def test_inbox_groups_conversations(capsys):
    def message(conversation, sender, content, ago):
        return DirectMessage(conversation_id=conversation, sender=sender, content=content,
                             create_time=(NOW - ago) * 1000)

    cli.show_inbox(PLAIN, [
        message("0:1:111:222", 222, '{"text":"Yo"}', 900),
        message("0:1:111:333", 111, '{"text":"Friday?"}', 90_000),
        message("0:1:111:222", 111, '{"text":"haha"}', 300),
        message("0:1:111:222", 222, '{"itemId":"7"}', 600),
    ], own_id="111")
    lines = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert lines[0] == ["User", "222", "5m"]
    assert [line[3:] for line in lines[1:4]] == [["Them", "Yo"], ["Them", "Not", "a", "text", "message"], ["You", "haha"]]
    assert lines[5] == ["User", "333", "1d"]
    assert lines[6][3:] == ["You", "Friday?"]


def _strip_ansi(text: str) -> str:
    import re

    return re.sub(r"\033(\[[0-9;?]*[A-Za-z]|\]8;[^\033]*\033\\)", "", text)


# --- QR codes -------------------------------------------------------------------------------


def _fake_qr(size: int = 25) -> list[list[bool]]:
    grid = [[(x * y + x) % 3 == 0 for x in range(size)] for y in range(size)]
    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for y in range(-1, 8):
            for x in range(-1, 8):
                if 0 <= top + y < size and 0 <= left + x < size:
                    ring = max(abs(y - 3), abs(x - 3))
                    grid[top + y][left + x] = ring in (0, 1, 3)
    return grid


def _png(grid: list[list[bool]], side: int, *, palette: bool) -> bytes:
    """Encode modules as an image whose size is not a multiple of the module count."""
    margin, inner = 10, side - 20
    dark = [[False] * side for _ in range(side)]
    for y in range(inner):
        for x in range(inner):
            dark[margin + y][margin + x] = grid[y * len(grid) // inner][x * len(grid) // inner]

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    if palette:  # 1 bit per pixel, as TikTok sends it
        rows = [int("".join("1" if d else "0" for d in row), 2).to_bytes(side // 8, "big") for row in dark]
        head, extra = struct.pack(">IIBBBBB", side, side, 1, 3, 0, 0, 0), chunk(b"PLTE", b"\xff\xff\xff\0\0\0")
        raw = b"".join(b"\0" + row for row in rows)
    else:  # RGB with the "up" filter
        head, extra, raw, prev = struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0), b"", b"", bytes(side * 3)
        for row in dark:
            line = b"".join(b"\0\0\0" if d else b"\xff\xff\xff" for d in row)
            raw += b"\2" + bytes((a - b) & 255 for a, b in zip(line, prev, strict=True))
            prev = line
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + extra + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


@pytest.mark.parametrize("palette", [True, False])
def test_qr_image_survives_the_trip_to_the_terminal(palette):
    grid = _fake_qr()
    modules = _ui.qr_modules(_png(grid, 208, palette=palette))
    assert modules == grid
    drawn = [_strip_ansi(line) for line in _ui.render_qr(modules).splitlines()]
    pixels = [[c in half for c in line] for line in drawn for half in ("▀█", "▄█")]
    assert [row[2:-2] for row in pixels[2:2 + len(grid)]] == grid
    assert not any(pixels[0] + pixels[1])  # quiet zone


def test_qr_reader_rejects_other_images():
    assert _ui.qr_modules(b"not a png") is None
    assert _ui.qr_modules(_png(_fake_qr(), 208, palette=True)[:200]) is None
    assert _ui.qr_modules(_png([[True] * 25] * 25, 208, palette=True)) is None


# --- parser and help ------------------------------------------------------------------------


def test_help_covers_every_command(capsys):
    assert cli.main([]) == 0
    text = capsys.readouterr().out
    parser = cli._build_parser()
    commands = next(a for a in parser._actions if a.dest == "command").choices
    assert set(cli.SUMMARIES) == set(commands) - {"login-qr"}
    for name in cli.SUMMARIES:
        assert f"  {name} " in text
        with pytest.raises(SystemExit) as stop:
            cli.main([name, "--help"])
        assert stop.value.code == 0


def test_parser_accepts_shared_options_anywhere():
    parse = cli._build_parser().parse_args
    for argv in (["--settings", "a.json", "--no-color", "me"], ["me", "--no-color", "--settings", "a.json"]):
        args = parse(argv)
        assert (args.settings, args.no_color, args.proxy) == ("a.json", True, None)
    assert parse(["comments", "1", "--count", "5", "--replies", "--json"]).count == 5
    assert parse(["login"]).login_method is None
    assert parse(["login", "--save", "x.json", "qr"]).save == parse(["login", "qr", "--save", "x.json"]).save == "x.json"
    assert parse(["login", "password", "me@x.com", "--method", "http"]).method == "http"
    assert parse(["login", "cdp", "--cdp-url", "http://h:1"]).cdp_url == "http://h:1"
    assert parse(["login-qr", "--timeout", "60"]).timeout == 60.0


@pytest.mark.parametrize(("argv", "message"), [
    (["serach", "x"], "There is no 'serach' command.\nDid you mean: tiktokrapi search"),
    (["login", "qrr"], "There is no 'qrr' command.\nDid you mean: tiktokrapi login qr"),
    (["video"], "Missing link.\nSee: tiktokrapi video --help"),
])
def test_wrong_usage_suggests_a_fix(argv, message, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(argv)
    assert stop.value.code == 2
    assert capsys.readouterr().err == f"error: {message}\n"


# --- commands -------------------------------------------------------------------------------


def test_json_keeps_original_text(run, monkeypatch):
    monkeypatch.setattr(FakeClient, "video", make_video(desc="東京 🍜"))
    code, out, _ = run("search", "x", "--count", "2", "--json")
    assert code == 0
    assert "東京 🍜" in out
    assert [v["url"] for v in json.loads(out)] == [FakeClient.video.url] * 2


def test_user_with_posts(run):
    code, out, _ = run("user", "@khaby.lame", "--posts", "3")
    assert code == 0
    assert "Latest posts  3" in out
    assert out.count("Street food night in Lagos") == 3


def test_download_prints_only_the_path_when_piped(run):
    code, out, err = run("download", "1")
    assert (code, out, err) == (0, "7668397906239425813.mp4\n", "")
    code, out, _ = run("download", "1", tty=True)
    assert out.startswith("✓ Saved 7668397906239425813.mp4  4 KB\n  @khaby.lame · 1:03 · 1080×1920\n")


def test_wrong_media_type_points_to_the_right_command(run, monkeypatch):
    assert "tiktokrapi download 7668397906239425813" in run("photo", "1")[2]
    monkeypatch.setattr(FakeClient, "video", make_photo())
    assert "tiktokrapi photo 7668397906239425813" in run("download", "1")[2]


def test_inbox_needs_login(run, monkeypatch):
    monkeypatch.setattr(FakeHttp, "is_logged_in", False)
    code, _, err = run("inbox")
    assert code == 1
    assert err == "error: You are not logged in.\nLog in with: tiktokrapi login\n"


def test_inbox_still_works_without_account_details(run, monkeypatch):
    def refuse(_self):
        raise exceptions.AuthError("403: ")

    message = DirectMessage(conversation_id="0:1:1:2", sender=2, content='{"text":"Yo"}', create_time=NOW * 1000)
    monkeypatch.setattr(FakeClient, "account_info", refuse, raising=False)
    monkeypatch.setattr(FakeClient, "direct_inbox",
                        lambda _self, limit: IMResponse(inboxes=[IMInboxPage(messages=[message])]), raising=False)
    code, out, _ = run("inbox")
    assert code == 0
    assert "Yo" in out


@pytest.mark.parametrize(("exc", "message", "hint"), [
    (exceptions.SignatureError("200 with empty body"), "TikTok did not answer", "Wait a few minutes"),
    (exceptions.RateLimited("429 from server"), "TikTok did not answer", "Wait a few minutes"),
    (exceptions.AuthError("403: "), "TikTok refused this request.", "It may need an account"),
    (exceptions.SignerError("signer did not start. stderr: node:internal"), "The request signer could not start.", "Node.js"),
    (CurlError("curl: (6) Could not resolve host"), "Could not reach TikTok.", "internet connection"),
    (ValueError("Could not extract TikTok video ID from: 'nope'"), "'nope' is not a TikTok link or post ID.", ""),
    (exceptions.NotFound("video is unavailable"), "video is unavailable", ""),
])
def test_errors_say_what_to_do(run, monkeypatch, exc, message, hint):
    def fail(_self, _target):
        raise exc

    monkeypatch.setattr(FakeClient, "video_info", fail)
    code, out, err = run("video", "nope")
    assert (code, out) == (1, "")
    assert err.startswith(f"error: {message}")
    assert hint in err
    with pytest.raises(type(exc)):
        run("video", "nope", "--debug")


def test_bad_settings_files_are_reported(run, monkeypatch, tmp_path):
    code, _, err = run("me", "--settings", "typo.json")
    assert code == 1
    assert "There is no settings file at typo.json." in err
    (tmp_path / "settings.json").write_text("{broken")
    monkeypatch.setattr(FakeClient, "from_settings",
                        classmethod(lambda cls, path, **_: json.loads(path.read_text())), raising=False)
    assert "settings.json is not a valid settings file." in run("video", "1")[2]


# --- login ----------------------------------------------------------------------------------


@pytest.fixture
def login_client(monkeypatch):
    calls: list[tuple[str, str]] = []

    class LoginClient(FakeClient):
        class _QR:
            qrcode_png = _png(_fake_qr(), 208, palette=True)

            def save_png(self, path):
                Path(path).write_bytes(self.qrcode_png)
                return Path(path)

        def login_qr(self, *, on_qr, on_status, timeout):
            on_qr(self._QR())
            for state in ("new", "new", "scanned", "confirmed"):
                on_status(state)

        def login_by_sessionid(self, sessionid):
            calls.append(("sessionid", sessionid))

        def dump_settings(self, path):
            Path(path).write_text("{}")
            return Path(path)

        def account_info(self):
            return {"data": {"username": "tester"}}

    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **_: calls.append(("opened", str(cmd[-1]))))
    monkeypatch.setattr(cli.platform, "system", lambda: "Darwin")
    return LoginClient, calls


def test_login_menu_and_qr_file(run, monkeypatch, login_client, tmp_path):
    client, calls = login_client
    monkeypatch.setattr(cli, "Client", client)
    answers = iter(["9", ""])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    code, out, _ = run("login", "--save", "acct.json")
    assert code == 0
    assert "QR code" in out and "(recommended)" in out
    assert "Type a number from 1 to 5" in out
    assert out.count("Waiting for you to scan") == 0  # already said by the QR message
    assert "Scanned. Now tap Confirm" in out
    assert "✓ Logged in as @tester" in out and "Session saved to acct.json" in out
    assert (tmp_path / "acct.json").exists()
    assert calls == [("opened", cli.DEFAULT_QR_FILE)]


def test_login_qr_is_drawn_in_a_colour_terminal(monkeypatch, login_client, tmp_path, capsys):
    client, calls = login_client
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "Client", client)
    monkeypatch.setattr(UI, "detect", classmethod(lambda cls, no_color=False: UI(color=True, tty=True)))
    monkeypatch.setattr(cli.shutil, "get_terminal_size", lambda *_, **__: cli.os.terminal_size((100, 40)))
    assert cli.main(["login", "qr"]) == 0
    assert "▀" in capsys.readouterr().out
    assert calls == [] and not (tmp_path / cli.DEFAULT_QR_FILE).exists()

    monkeypatch.setattr(cli.shutil, "get_terminal_size", lambda *_, **__: cli.os.terminal_size((100, 12)))
    assert cli.main(["login", "qr", "--no-open"]) == 0  # window too short: fall back to the file
    assert calls == [] and (tmp_path / cli.DEFAULT_QR_FILE).exists()


def test_login_with_session_id_asks_privately(run, monkeypatch, login_client):
    client, calls = login_client
    monkeypatch.setattr(cli, "Client", client)
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt="": " my_secret ")
    code, out, _ = run("login", "session")
    assert code == 0
    assert calls == [("sessionid", "my_secret")]
    assert "my_secret" not in out


def test_login_problems(run, monkeypatch, login_client):
    client, _ = login_client
    monkeypatch.setattr(cli, "Client", client)

    def expired(_self, **_):
        raise exceptions.LoginError("QR login ended with status='expired'", code="expired")

    monkeypatch.setattr(client, "login_qr", expired)
    assert run("login", "qr")[2] == "error: The QR code expired.\nGet a new code: tiktokrapi login qr\n"

    def no_terminal(_prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", no_terminal)
    assert "there is no terminal" in run("login")[2]


# --- actions, batch downloads, LIVE, and messages ---------------------------------------------


def test_rejected_action_fails_the_command(run, monkeypatch):
    rejected = {"status_code": 8, "status_msg": "Too fast"}
    monkeypatch.setattr(FakeClient, "like", lambda self, _: rejected, raising=False)
    code, out, err = run("like", "123")
    assert (code, out) == (1, "")
    assert "TikTok rejected this action: Too fast (code 8)." in err
    code, out, err = run("like", "123", "--json")
    assert code == 1 and json.loads(out) == rejected and "Too fast" in err


@pytest.mark.parametrize(("command", "answer", "says"), [
    (("like", "123"), {"status_code": 0, "is_digg": 0}, None),
    (("like", "123"), {"status_code": 0, "is_digg": 1}, "ignored the like"),
    (("like", "123", "--undo"), {"status_code": 0, "is_digg": 1}, None),
    (("like", "123", "--undo"), {"status_code": 0, "is_digg": 0}, "ignored the unlike"),
    (("comment", "123", "hi"), {"status_code": 0, "comment": {"cid": "9", "status": 1}}, None),
    (("comment", "123", "hi"), {"status_code": 0, "comment": {"cid": "9", "status": 2}}, "isn't showing it"),
])
def test_an_action_tiktok_drops_fails_the_command(run, monkeypatch, command, answer, says):
    for name in ("like", "unlike", "comment"):
        monkeypatch.setattr(FakeClient, name, lambda self, *_, **__: answer, raising=False)
    code, out, err = run(*command)
    if says is None:
        assert (code, err) == (0, "") and "✓" in out
        return
    assert (code, out) == (1, "") and says in err
    code, out, err = run(*command, "--json")
    assert code == 1 and json.loads(out) == answer and says in err


def test_batch_download_reports_failures(run, monkeypatch):
    good, bad = make_video(id="1"), make_video(id="2")
    monkeypatch.setattr(FakeClient, "iter_user_posts", lambda self, _user, amount: iter([good, bad]))
    save = FakeClient.video_download

    def flaky(self, video_id, folder, video):
        if video_id == "2":
            raise exceptions.RateLimited("429")
        return save(self, video_id, folder, video)

    monkeypatch.setattr(FakeClient, "video_download", flaky)
    code, out, err = run("download", "--user", "someone")
    assert (code, out) == (1, "1.mp4\n")
    assert "1 of 2 videos could not be saved." in err and "limiting your connection" in err


def test_batch_download_with_nothing_new_is_not_a_failure(run, monkeypatch, tmp_path):
    monkeypatch.setattr(FakeClient, "iter_user_posts", lambda self, _user, amount: iter([self.video]))
    (tmp_path / "seen.txt").write_text(FakeClient.video.id + "\n")
    code, out, err = run("download", "--user", "someone", "--count", "1", "--archive", "seen.txt", tty=True)
    assert code == 0 and "Nothing new to save (1 skipped)." in out and not err


@pytest.mark.parametrize(("options", "limit"), [([], 0), (["--count", "3"], 3), (["--count", "0"], 0)])
def test_live_watch_only_stops_when_asked(run, monkeypatch, options, limit):
    seen = {}

    def stream(self, _target, *, max_events, duration_s, on_reconnect):
        seen["limit"] = max_events
        return iter([])

    monkeypatch.setattr(FakeClient, "stream_live_events", stream, raising=False)
    code, out, _ = run("live", "--watch", "@someone", *options)
    assert code == 0 and seen["limit"] == limit
    assert "Nothing came through" in out


def test_explore_categories_show_names_and_ids_only(run, monkeypatch):
    category = ExploreCategory(type=104, name="Comedy", text="pc_web_explorePage_topics_comedy")
    monkeypatch.setattr(FakeClient, "explore_categories", lambda self: [category], raising=False)
    _, out, _ = run("explore", "--categories")
    assert "Comedy" in out and "104" in out and "pc_web" not in out


def test_notifications_say_what_happened(run, monkeypatch):
    notices = [
        {"type": 41, "digg": {"from_user": [{"unique_id": "ada"}, {"unique_id": "bob"}], "merge_count": 3,
                              "comment": {"cid": None, "text": ""}, "aweme": {"desc": "My video"}}},
        {"type": 31, "comment": {"comment": {"text": "So\x1b good", "user": {"nickname": "Dee"}}}},
        {"type": 33, "follow": {"from_user": {"unique_id": "eve"}}},
        {"type": 999, "nid": "5"},
    ]
    data = {"notice_lists": [{"notice_list": notices}], "notice_count": [{"group": 2, "count": 4}, {"group": 3, "count": 0}, {"group": 540, "count": 9}]}
    monkeypatch.setattr(FakeClient, "notifications", lambda self: data, raising=False)
    monkeypatch.setattr(FakeClient, "notification_counts", lambda self: data, raising=False)
    _, out, _ = run("notifications")
    lines = [" ".join(ln.split()) for ln in out.splitlines()[2:]]
    assert lines == ["– Like @ada and 2 others · My video", "– Comment Dee · So good", "– New follower @eve", "– Other"]
    _, out, _ = run("notifications", "--counts")
    assert out.split() == ["Unread", "notifications", "Comments", "4"]


def test_notifications_ask_for_the_activity_group():
    spec = build_notifications()
    assert [g["group"] for g in json.loads(spec.params["group_list"])] == [500]


def test_dm_list_shows_the_ids_other_commands_need(run, monkeypatch):
    chat = ConversationInfo(conversation_id="0:1:10:20", conversation_short_id=77, conversation_type=1,
                            badge_count=3, core_info=ConversationCoreInfo(name="Ada"))
    resp = IMResponse(cmd=2006, conversation_list=ConversationListPage(conversations=[chat]))
    monkeypatch.setattr(FakeClient, "direct_conversations", lambda self, limit: resp, raising=False)
    _, out, _ = run("dm", "list")
    assert "Ada" in out and "0:1:10:20" in out and "77" in out


def test_refused_dm_fails_the_command(run, monkeypatch):
    refused = IMResponse(cmd=100, status_code=7, error_desc="blocked")
    monkeypatch.setattr(FakeClient, "direct_send", lambda self, *a, **k: refused, raising=False)
    code, out, err = run("dm", "send", "0:1:10:20", "hi", "--short-id", "77")
    assert (code, out) == (1, "") and "TikTok refused this request: blocked (code 7)." in err
    code, out, _ = run("dm", "send", "0:1:10:20", "hi", "--short-id", "77", "--json")
    assert code == 1 and json.loads(out)["status_code"] == 7
