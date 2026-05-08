"""Signer subprocess smoke tests. Offline — no network needed."""
import re

import pytest

from tiktokrapi.config import UA
from tiktokrapi.signer import Signer


@pytest.fixture(scope="module")
def signer():
    s = Signer(UA)
    yield s
    s.close()


def test_ping(signer):
    assert signer.ping() is True


def test_sign_appends_three_params(signer):
    url = (
        "https://www.tiktok.com/api/post/item_list/"
        "?aid=1988&secUid=MS4wLjABAAAA&count=10"
        "&device_id=7637222244732650776&app_name=tiktok_web"
        "&device_platform=web_pc&channel=tiktok_web&from_page=user&os=mac"
        "&msToken=ABC123"
    )
    out = signer.sign(url)
    assert "X-Bogus=" in out
    assert "X-Gnarly=" in out
    assert "msToken=ABC123" in out  # original msToken preserved
    # X-Bogus is exactly 28 chars after "DFSzs" prefix
    m = re.search(r"X-Bogus=(DFSzs[A-Za-z0-9_/+\-]+)", out)
    assert m, "X-Bogus missing or malformed"
    assert len(m.group(1)) >= 28


def test_xgnarly_starts_with_M(signer):
    url = "https://www.tiktok.com/api/recommend/item_list/?aid=1988&device_id=1&msToken=X"
    out = signer.sign(url)
    m = re.search(r"X-Gnarly=([^&]+)", out)
    assert m
    # Custom-base64 first char is the ChaCha magic byte 'K' (75) under custom alphabet → 'M'
    assert m.group(1).startswith("M")


def test_two_signatures_differ(signer):
    """Two signs of same URL produce different signatures (random key + timestamp)."""
    url = "https://www.tiktok.com/api/post/item_list/?aid=1988&secUid=X&msToken=Y"
    a = signer.sign(url)
    b = signer.sign(url)
    assert a != b


def test_subprocess_alive_after_many_calls(signer):
    """Worker is persistent — survives many calls."""
    url = "https://www.tiktok.com/api/post/item_list/?aid=1988&msToken=X"
    for _ in range(30):
        signer.sign(url)
    assert signer.ping()
