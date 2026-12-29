"""Sans-I/O specs that change your own account: privacy, blocks, and follow requests."""
from __future__ import annotations

from urllib.parse import urlencode

from . import RequestSpec

FROM_INBOX = 33  # where the website answers follow requests


def build_set_private(private: bool, *, csrf_token: str = "") -> RequestSpec:
    form = {"field": "private_account", "value": int(private), "confirmed": "true"}
    form["tt_csrf_token"] = csrf_token
    return RequestSpec(
        path="/api/privacy/user/settings/update/v1",
        method="POST",
        cleanup=private,
        params=form,
        body=urlencode(form),
        content_type="application/x-www-form-urlencoded",
        from_page="setting",
    )


def build_block_user(sec_user_id: str, *, block: bool) -> RequestSpec:
    return RequestSpec(
        path="/api/user/block/",
        method="POST",
        cleanup=block,
        params={"sec_user_id": sec_user_id, "block_type": int(block), "source": 3},
        from_page="user",
    )


def build_answer_follow_request(user_id: str, *, accept: bool) -> RequestSpec:
    return RequestSpec(
        path=f"/api/commit/follow/request/{'approve' if accept else 'reject'}/",
        method="POST",
        params={"from_user_id": user_id, "from": FROM_INBOX},
        from_page="fyp",
    )
