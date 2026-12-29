"""Action limits: spacing, hourly and daily caps, and stopping when TikTok gives a warning. No network."""
from __future__ import annotations

import asyncio
import contextlib
import json
import time

import pytest

from tiktokrapi import ActionLimits, AsyncClient, Client, RateLimiterPlugin, cli
from tiktokrapi.exceptions import ActionBlocked, ActionPaused, AuthError, UploadError
from tiktokrapi.im_proto import field_bytes, field_str, field_varint
from tiktokrapi.pacing import DAY, HOUR, ActionPacer
from tiktokrapi.settings import ActionHistory, ClientSettings, account_id

LOGIN = {"sessionid": "s1", "multi_sids": "700000001%3As1"}
OK = {"status_code": 0}
IGNORED = {"status_code": 0, "is_digg": 1}


class Signer:
    ua = "UA"

    def sign(self, url, body="", **_):
        return url

    def close(self):
        pass


class Resp:
    headers: dict[str, str] = {}
    cookies = None

    def __init__(self, data, status_code=200):
        self.status_code = status_code
        self.content = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.text = self.content.decode("latin-1")

    def json(self):
        return json.loads(self.text)


class TikTok:
    """Answers every request with `answers[path ending]`, else OK, and remembers what was sent."""

    def __init__(self, **answers):
        self.sent: list[str] = []
        self.answers = answers

    def answer(self, method, url):
        path = url.split("?")[0].rstrip("/")
        self.sent.append(path)
        found = next((a for end, a in self.answers.items() if path.endswith(end.replace("__", "/"))), OK)
        return found if isinstance(found, Resp) else Resp(found)

    def actions(self):
        return len(self.sent)


def make_client(server, path=None, *, login=LOGIN, **options):
    if path is not None and not path.exists():
        ClientSettings(cookies=login).dump(path)
    cl = (Client.from_settings(path, warmup=False, **options) if path is not None
          else Client(dict(login), signer=Signer(), warmup=False, **options))
    cl.signer = cl.http.signer = Signer()
    cl.http._send_once = lambda method, url, headers, body: server.answer(method, url)
    cl.http.raw_request = lambda method, url, **_: server.answer(method, url)
    return cl


def make_async_client(server, **options):
    ac = AsyncClient(dict(LOGIN), signer=Signer(), warmup=False, **options)

    async def send(method, url, headers, body):
        await asyncio.sleep(0)
        return server.answer(method, url)

    ac.http._send_once = send
    return ac


# --- spacing --------------------------------------------------------------------------------


def test_actions_wait_for_each_other_but_not_for_the_past(clock):
    cl = make_client(TikTok())
    cl.like("1")
    assert clock.slept == [0]
    cl.favorite("1", sec_uid="x")
    assert 29 < clock.slept[-1] <= 90
    clock.skip(600)
    cl.like("2")
    assert clock.slept[-1] == 0


def test_reading_never_waits_and_never_counts(clock):
    cl = make_client(TikTok(comment__list={"status_code": 0, "comments": []}))
    for _ in range(100):
        cl.comments("1")
    assert clock.slept == [] and cl.actions.count(DAY) == 0


def test_limits_can_be_changed_or_turned_off(clock):
    quick = make_client(TikTok(), action_limits=ActionLimits(gap=(1, 1)))
    quick.like("1")
    quick.like("2")
    assert 0.5 < clock.slept[-1] <= 1

    clock.slept.clear()
    free = make_client(TikTok(commit__item__digg=IGNORED), action_limits=None)
    for n in range(100):
        free.like(str(n))
    assert clock.slept == [] and free.actions.paused_until is None


@pytest.mark.parametrize("wrong", [{"gap": (9, 1)}, {"gap": (-1, 1)}, {"per_hour": 0}, {"pause_hours": -1}])
def test_nonsense_limits_are_rejected(wrong):
    with pytest.raises(ValueError):
        ActionLimits(**wrong)


@pytest.mark.parametrize(("limits", "span", "name"), [
    (ActionLimits(gap=(0, 0), per_hour=3), HOUR, "hour"),
    (ActionLimits(gap=(0, 0), per_day=3), DAY, "day"),
])
def test_a_reached_limit_holds_back_actions_until_it_frees_up(clock, limits, span, name):
    server = TikTok()
    cl = make_client(server, action_limits=limits)
    for n in range(3):
        cl.like(str(n))
    with pytest.raises(ActionPaused, match=f"3 actions in one {name}") as held:
        cl.like("4")
    assert server.actions() == 3 and held.value.reason == ""
    assert held.value.until.timestamp() == pytest.approx(clock.time() + span, abs=5)
    cl.delete_video("1")  # taking something back is never stopped
    assert server.actions() == 4
    clock.skip(span + 1)
    cl.like("5")


# --- warnings -------------------------------------------------------------------------------


def test_what_happened_to_our_test_account_stops_after_the_first_ignored_like(clock):
    server = TikTok(commit__item__digg=IGNORED)
    cl = make_client(server)
    cl.like("1")  # answers OK, and does not raise without check=True
    for act in (lambda: cl.favorite("1", sec_uid="x"), lambda: cl.comment("1", "test"), lambda: cl.unlike("1")):
        with pytest.raises(ActionPaused, match="TikTok ignored the last like"):
            act()
    assert server.actions() == 1
    clock.skip(24 * HOUR + 1)
    cl.favorite("1", sec_uid="x")
    assert server.actions() == 2


@pytest.mark.parametrize("answer", [
    {"status_code": 2150, "status_msg": "too fast"},
    {"status_code": 0, "comment": {"cid": "1", "status": 2}},
    {"status_code": 0, "verify_center_decision_conf": "x"},
    Resp({}, 429),
])
def test_other_warnings_also_start_a_break(answer):
    cl = make_client(TikTok(comment__publish=answer))
    try:
        cl.comment("1", "hello")
    except Exception as exc:
        assert not isinstance(exc, ActionPaused)
    assert cl.actions.paused_until is not None and cl.actions.paused_because


@pytest.mark.parametrize("code", [10204, 10222, 5])
def test_a_missing_or_private_post_is_not_a_warning(code):
    cl = make_client(TikTok(comment__publish={"status_code": code}))
    cl.comment("1", "hello")
    assert cl.actions.paused_until is None


@pytest.mark.parametrize("ended", [{"status_code": 8, "status_msg": "Login expired"}, Resp({}, 401)])
def test_an_ended_login_is_a_warning_only_after_other_actions(ended, clock):
    server = TikTok(comment__publish=ended)

    def comment(cl):
        with contextlib.suppress(AuthError):
            cl.comment("1", "hello")

    cl = make_client(server)
    comment(cl)
    assert cl.actions.paused_until is None  # it had simply run out
    clock.skip(DAY + 1)
    cl.like("1")
    comment(cl)
    assert cl.actions.paused_until is not None


def test_a_follow_that_never_shows_up_starts_a_break(monkeypatch):
    from tests.test_cli import make_user

    cl = make_client(TikTok())
    monkeypatch.setattr("tiktokrapi.services.interact.time.sleep", lambda _s: None)
    cl.services.interact._get_user_detail = lambda **_: make_user("x").model_copy(update={"relation": 0})
    with pytest.raises(ActionBlocked, match="ignored the follow"):
        cl.follow(user_id="1", sec_user_id="s", check=True)
    assert cl.actions.paused_because == "TikTok ignored the last follow"


def test_a_break_can_be_ended_early():
    cl = make_client(TikTok(commit__item__digg=IGNORED))
    cl.like("1")
    cl.actions.resume()
    cl.favorite("1", sec_uid="x")


# --- the history belongs to the account -----------------------------------------------------


def test_the_history_holds_across_scripts(tmp_path, clock):
    path = tmp_path / "settings.json"
    make_client(TikTok(), path).like("1")
    second = make_client(TikTok(commit__item__digg=IGNORED), path)
    second.like("2")
    assert 29 < clock.slept[-1] <= 90
    with pytest.raises(ActionPaused):
        make_client(TikTok(), path).comment("1", "hello")


def test_two_running_scripts_see_each_other(tmp_path):
    path = tmp_path / "settings.json"
    first, second = make_client(TikTok(), path), make_client(TikTok(commit__item__digg=IGNORED), path)
    second.like("1")
    first._persist_state()  # a new cookie arrives and the first script saves its own state
    with pytest.raises(ActionPaused):
        first.like("2")
    first.actions.resume()
    second.favorite("1", sec_uid="x")


def test_logging_in_again_keeps_the_break_but_another_account_starts_fresh(tmp_path):
    path = tmp_path / "settings.json"
    make_client(TikTok(commit__item__digg=IGNORED), path).like("1")

    same = make_client(TikTok(), login={"sessionid": "s2", "multi_sids": "700000001%3As2"})
    same.dump_settings(path)
    assert ClientSettings.load(path).cookies["sessionid"] == "s2"
    with pytest.raises(ActionPaused):
        make_client(TikTok(), path).like("2")

    other = make_client(TikTok(), login={"sessionid": "s3", "multi_sids": "700000002%3As3"})
    other.dump_settings(path)
    make_client(TikTok(), path).like("2")


def test_switching_a_client_to_another_account_switches_the_history():
    cl = make_client(TikTok(commit__item__digg=IGNORED))
    cl.like("1")
    before = cl.get_settings()
    cl.set_settings(ClientSettings(cookies={"sessionid": "s9", "multi_sids": "700000009%3As9"}))
    assert cl.actions.paused_until is None and cl.actions.count(DAY) == 0
    cl.set_settings(before)
    assert cl.actions.paused_until is not None


def test_old_settings_files_still_load(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"version": 1, "cookies": {"sessionid": "x"}}))
    assert ClientSettings.load(path).actions == ActionHistory()


def test_account_id_needs_a_real_id():
    assert account_id({"multi_sids": "700000001%3Aabc"}) == "700000001"
    assert account_id({"multi_sids": "abc"}) == account_id({}) == ""


def test_a_read_only_settings_file_does_not_stop_actions():
    def fail():
        raise PermissionError

    pacer = ActionPacer(ActionLimits(), save=fail)
    pacer.wait()
    assert pacer.count(DAY) == 1


# --- async ----------------------------------------------------------------------------------


def test_async_actions_started_together_stop_at_the_first_warning(clock):
    server = TikTok(commit__item__digg=IGNORED)

    async def go():
        async with make_async_client(server) as ac:
            return await asyncio.gather(*(ac.like(str(n)) for n in range(5)), return_exceptions=True), ac.actions

    results, pacer = asyncio.run(go())
    assert [type(r) for r in results].count(ActionPaused) == 4 and server.actions() == 1
    assert pacer.count(DAY) == 1  # the four that never went out don't count


def test_a_cancelled_async_action_does_not_count(monkeypatch):
    async def go():
        async with make_async_client(TikTok()) as ac:
            await ac.like("1")
            started = asyncio.Event()

            async def forever(_seconds):
                started.set()
                await asyncio.Event().wait()

            monkeypatch.setattr("tiktokrapi.pacing.asyncio.sleep", forever)
            task = asyncio.create_task(ac.like("2"))
            await started.wait()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            return ac.actions.history.times

    assert len(asyncio.run(go())) == 1


def test_async_requests_started_together_keep_their_delay():
    async def go():
        ac = make_async_client(TikTok(), delay_range=(0.05, 0.05))
        begun, sent = time.monotonic(), []

        async def one():
            await ac.http._maybe_delay()
            sent.append(time.monotonic() - begun)

        await asyncio.gather(*(one() for _ in range(5)))
        await ac.close()
        return sent

    sent = asyncio.run(go())
    assert all(b - a > 0.03 for a, b in zip(sent, sent[1:], strict=False)) and sent[-1] > 0.18


def test_the_rate_limiter_plugin_does_not_block_other_async_work():
    async def go():
        ac = make_async_client(TikTok(), plugins=[RateLimiterPlugin(300)])
        ticks = 0

        async def other_work():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01)
                ticks += 1

        work = asyncio.create_task(other_work())
        await asyncio.gather(ac.comments("1"), ac.comments("2"))
        work.cancel()
        await ac.close()
        return ticks

    assert asyncio.run(go()) >= 5


def test_an_async_upload_shares_the_history_even_when_it_fails(tmp_path, monkeypatch):
    video = tmp_path / "a.mp4"
    video.write_bytes(b"0" * 10)
    monkeypatch.setattr("tiktokrapi.mixins.upload.UploadMixin._warm_up_studio", lambda self: None)
    monkeypatch.setattr("tiktokrapi.http.HttpClient.raw_request",
                        lambda self, *a, **k: self.actions.pause("TikTok refused the post") or Resp({}))

    async def go():
        async with make_async_client(TikTok()) as ac:
            with pytest.raises(UploadError):
                await ac.upload(video, "hi")
            assert ac.actions.count(DAY) == 1
            with pytest.raises(ActionPaused):
                await ac.like("1")

    asyncio.run(go())


# --- messages, LIVE chat, and posts ---------------------------------------------------------


def im_reply(check_message=""):
    body = field_varint(1, 1) + field_varint(5, 7 if check_message else 0) + field_str(6, check_message)
    return Resp(field_varint(1, 100) + field_bytes(6, field_bytes(100, body)))


def test_messages_take_turns_but_marking_as_read_does_not(clock):
    server = TikTok(message__send=im_reply(), conversation__mark_read=im_reply(), message__recall=im_reply())
    cl = make_client(server)
    cl.direct_mark_read("c", conversation_short_id=1)
    assert clock.slept == []
    cl.direct_send("c", "hi", conversation_short_id=1)
    cl.direct_recall_message("c", conversation_short_id=1, server_message_id=1)
    assert cl.actions.count(DAY) == 2 and clock.slept[-1] > 29


def test_a_post_that_may_not_go_out_fails_before_uploading(tmp_path):
    video = tmp_path / "a.mp4"
    video.write_bytes(b"0" * 10)
    server = TikTok()
    cl = make_client(server)
    cl.actions.pause("TikTok ignored the last like")
    with pytest.raises(ActionPaused):
        cl.upload(video, "hi")
    assert server.sent == []


def test_live_chat_takes_turns(clock):
    cl = make_client(TikTok())
    cl.live_send_chat("1", "hi")
    cl.live_send_chat("1", "hi again")
    assert cl.actions.count(DAY) == 2 and clock.slept[-1] > 29


# --- command line ---------------------------------------------------------------------------


@pytest.fixture
def terminal(tmp_path, monkeypatch, capsys):
    """Run commands in an empty folder, against a TikTok that ignores likes."""
    monkeypatch.chdir(tmp_path)
    server = TikTok(commit__item__digg=IGNORED)
    path = tmp_path / "settings.json"

    class FakeClient(Client):
        @classmethod
        def from_settings(cls, file, **options):
            return make_client(server, path, **options)

    ClientSettings(cookies=LOGIN).dump(path)
    monkeypatch.setattr(cli, "Client", FakeClient)

    def run(*argv):
        code = cli.main(list(argv))
        out = capsys.readouterr()
        return code, out.out, out.err

    run.server = server
    return run


def test_commands_explain_the_break_and_can_end_it(terminal):
    code, out, err = terminal("like", "7461970951853460742")
    assert code == 1 and out == "" and "ignored the like" in err and "Actions are now paused until" in err

    code, _, err = terminal("comment", "7461970951853460742", "hello")
    assert code == 1 and "because TikTok ignored the last like" in err and "limits --resume" in err
    assert terminal.server.actions() == 1

    code, out, _ = terminal("limits")
    assert code == 0 and "1 of 15" in out and "paused until" in out and "TikTok ignored the last like" in out
    assert json.loads(terminal("limits", "--json")[1])["paused_because"] == "TikTok ignored the last like"

    code, out, _ = terminal("limits", "--resume")
    assert code == 0 and "ready" in out
    code, _, err = terminal("comment", "7461970951853460742", "hello")
    assert code == 0 and "Waiting" in err and "between your account's actions" in err


def test_limits_needs_a_login(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["limits"]) == 1 and "not logged in" in capsys.readouterr().err
