"""Actions must never be sent twice when TikTok may already have carried them out."""
from __future__ import annotations

import asyncio

import pytest
from curl_cffi import CurlError
from curl_cffi.const import CurlECode

from tiktokrapi import AsyncClient, Client, ProxyPool, exceptions
from tiktokrapi.endpoints import direct as ep_direct

LOST_REPLY = CurlError("timed out", CurlECode.OPERATION_TIMEDOUT)
NO_CONNECTION = CurlError("proxy is down", CurlECode.COULDNT_CONNECT)
VIDEO = "7000000000000000001"


class FakeSigner:
    ua = "UA"

    def sign(self, url, **_):
        return url

    def close(self):
        pass


class Resp:
    headers: dict[str, str] = {}
    cookies = None

    def __init__(self, status_code=200, text='{"status_code": 0}', content=None):
        self.status_code, self.text = status_code, text
        self.content = text.encode() if content is None else content

    def json(self):
        return {"status_code": 0}


class Server:
    """Answers with `outcomes` in order, repeating the last one, and records what it received."""

    def __init__(self, *outcomes):
        self.outcomes, self.received = list(outcomes), []

    def answer(self, method, url, **_):
        self.received.append((method, url.split("?")[0]))
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def call(kind, server, action, **options):
    """Run `action(client)` against `server` on the sync or the async client."""
    options = {"signer": FakeSigner(), "max_retries": 2, "backoff_base": 0, "warmup": False, **options}
    if kind == "sync":
        cl = Client(cookies={"sessionid": "x"}, **options)
        cl.http.session.request = server.answer
        return action(cl)

    async def run():
        cl = AsyncClient(cookies={"sessionid": "x"}, **options)

        async def answer(*args, **kwargs):
            return server.answer(*args, **kwargs)

        cl.http.session.request = answer
        return await action(cl)

    return asyncio.run(run())


ACTIONS = {
    "comment": lambda cl: cl.comment(VIDEO, "hi"),
    "like": lambda cl: cl.like(VIDEO),
    "live chat": lambda cl: cl.live_send_chat(VIDEO, "hi"),
    "direct message": lambda cl: cl.direct_send("0:1:1:2", "hi", conversation_short_id=5),
}
READS = {
    "posts": lambda cl: cl.user_posts("MS4wLjABAAAA_x"),
    "inbox": lambda cl: cl.direct_inbox(),
    "conversations": lambda cl: cl.direct_conversations(),
}

both_clients = pytest.mark.parametrize("kind", ["sync", "async"])


@both_clients
@pytest.mark.parametrize("action", ACTIONS.values(), ids=ACTIONS)
@pytest.mark.parametrize("failure", [LOST_REPLY, Resp(503, "busy")], ids=["lost reply", "server error"])
def test_action_is_sent_once_when_it_may_have_worked(kind, action, failure):
    server = Server(failure)
    with pytest.raises(exceptions.TikTokError):
        call(kind, server, action)
    assert len(server.received) == 1


@both_clients
@pytest.mark.parametrize("failure", [NO_CONNECTION, Resp(429, "slow down")], ids=["no connection", "429"])
def test_action_is_retried_when_it_cannot_have_worked(kind, failure):
    server = Server(failure, Resp())
    pool = ProxyPool(["http://dead:1", "http://good:2"])
    assert call(kind, server, ACTIONS["comment"], proxy_pool=pool) == {"status_code": 0}
    assert len(server.received) == 2
    assert pool.current == "http://good:2"


@both_clients
@pytest.mark.parametrize("read", READS.values(), ids=READS)
@pytest.mark.parametrize("failure", [LOST_REPLY, Resp(503, "busy")], ids=["lost reply", "server error"])
def test_reads_are_always_retried(kind, read, failure):
    server = Server(failure)
    with pytest.raises(exceptions.TikTokError):
        call(kind, server, read)
    assert len(server.received) == 3


@both_clients
def test_services_follow_the_same_rule(kind):
    write, read = Server(LOST_REPLY), Server(LOST_REPLY)
    with pytest.raises(exceptions.NetworkError):
        call(kind, write, lambda cl: cl.services.direct.send("0:1:1:2", "hi", conversation_short_id=5))
    with pytest.raises(exceptions.NetworkError):
        call(kind, read, lambda cl: cl.services.direct.inbox())
    assert (len(write.received), len(read.received)) == (1, 3)


def test_publishing_an_upload_is_sent_once():
    server = Server(LOST_REPLY)
    with pytest.raises(exceptions.NetworkError):
        call("sync", server, lambda cl: cl._publish_post({}))
    assert len(server.received) == 1


def test_only_dm_reads_are_marked_repeatable():
    writes = {v for k, v in vars(ep_direct).items() if k.startswith("IM_PATH_")} - ep_direct.IM_READ_PATHS
    assert writes == {
        ep_direct.IM_PATH_SEND, ep_direct.IM_PATH_CREATE_CONVERSATION, ep_direct.IM_PATH_MARK_READ,
        ep_direct.IM_PATH_DELETE_CONVERSATION, ep_direct.IM_PATH_DELETE_MESSAGE,
        ep_direct.IM_PATH_RECALL_MESSAGE, ep_direct.IM_PATH_SET_PROPERTY, ep_direct.IM_PATH_INPUT_STATUS,
    }
