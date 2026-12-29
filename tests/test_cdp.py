"""Unit tests for zero-dependency CDP session harvester helpers."""
import pytest

from tiktokrapi.auth.cdp import _select_cdp_target, _ws_encode_text
from tiktokrapi.exceptions import AuthError


def test_select_cdp_target_prefers_tiktok_page():
    targets = [
        {"type": "page", "url": "https://example.com", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/1"},
        {"type": "service_worker", "url": "https://www.tiktok.com/sw.js", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/2"},
        {"type": "page", "url": "https://www.tiktok.com/foryou", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/3"},
    ]
    assert _select_cdp_target(targets)["webSocketDebuggerUrl"] == "ws://127.0.0.1:9222/3"


def test_select_cdp_target_falls_back_to_first_page():
    targets = [
        {"type": "page", "url": "about:blank", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/1"},
    ]
    assert _select_cdp_target(targets)["webSocketDebuggerUrl"] == "ws://127.0.0.1:9222/1"


def test_select_cdp_target_raises_when_none():
    with pytest.raises(AuthError):
        _select_cdp_target([])


def test_ws_encode_text_masks_and_sets_fin_opcode():
    frame = _ws_encode_text('{"id":1}')
    assert frame[0] == 0x81  # FIN + text
    assert frame[1] & 0x80  # MASK bit set
    length = frame[1] & 0x7F
    assert length == 8
    mask = frame[2:6]
    payload = bytes(b ^ mask[i % 4] for i, b in enumerate(frame[6:]))
    assert payload == b'{"id":1}'
