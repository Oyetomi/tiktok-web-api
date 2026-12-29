"""Pure-Python signer unit & round-trip tests (offline, zero Node.js required)."""
from __future__ import annotations

import asyncio
import hashlib
import re

import pytest

from tiktokrapi.config import UA
from tiktokrapi.exceptions import SignerError
from tiktokrapi.signer import (
    PythonSigner,
    Signer,
    decode_xbogus,
    decode_xgnarly,
    encode_xbogus,
    encode_xgnarly,
)


@pytest.fixture(scope="module")
def signer():
    s = Signer(UA)
    yield s
    s.close()


def test_ping(signer):
    assert isinstance(signer, PythonSigner)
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
    assert "msToken=ABC123" in out
    m = re.search(r"X-Bogus=(DFSzs[A-Za-z0-9_/+\-]+)", out)
    assert m, "X-Bogus missing or malformed"
    assert len(m.group(1)) == 28


def test_xgnarly_starts_with_M_and_roundtrips(signer):
    url = "https://www.tiktok.com/api/recommend/item_list/?aid=1988&device_id=1&msToken=X"
    out = signer.sign(url, body="hello=1", ubcode=8)
    m_xg = re.search(r"X-Gnarly=([^&]+)", out)
    m_xb = re.search(r"X-Bogus=([^&]+)", out)
    assert m_xg and m_xb

    # Leading magic byte 'K' (75) under X-Gnarly's custom base64 alphabet encodes to 'M'
    assert m_xg.group(1).startswith("M")

    dec_xg = decode_xgnarly(m_xg.group(1))
    fields = dec_xg["fields"]
    assert fields[1] == 65
    assert fields[2] == 8
    assert fields[3] == hashlib.md5(b"aid=1988&device_id=1&msToken=X").hexdigest()
    assert fields[4] == hashlib.md5(b"hello=1").hexdigest()
    assert fields[5] == hashlib.md5(UA.encode("utf-8")).hexdigest()
    assert fields[9] == "5.1.3-ZTCA"
    assert fields[10] == "1.0.0.368"
    assert 5 <= dec_xg["rounds"] <= 20

    dec_xb = decode_xbogus(m_xb.group(1))
    assert dec_xb["checksum_ok"] is True
    assert dec_xb["version"] == 64
    assert dec_xb["header"] == b"\x02\xff"


def test_two_signatures_differ(signer):
    url = "https://www.tiktok.com/api/post/item_list/?aid=1988&secUid=X&msToken=Y"
    a = signer.sign(url)
    b = signer.sign(url)
    assert a != b


def test_deterministic_xbogus_and_xgnarly():
    qs = "aid=1988&count=10&msToken=ABC123"
    ua = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
    # Verified bit-for-bit against local reference implementation
    xb = encode_xbogus(qs, ua, timestamp=1700000000)
    assert xb == "DFSzswSLiIxANS5MtmWx-t9WcBrt"
    assert decode_xbogus(xb)["timestamp"] == 1700000000

    fixed_key = bytes(range(48))
    xg1 = encode_xgnarly(
        qs,
        "",
        ua,
        {"totalFetchRequests": 10, "interceptedFetchRequests": 5},
        ubcode=8,
        timestamp_ms=1700000000123,
        random_low16=b"\x12\x34",
        random_32=b"\xaa\xbb\xcc\xdd",
        random_key=fixed_key,
    )
    xg2 = encode_xgnarly(
        qs,
        "",
        ua,
        {"totalFetchRequests": 10, "interceptedFetchRequests": 5},
        ubcode=8,
        timestamp_ms=1700000000123,
        random_low16=b"\x12\x34",
        random_32=b"\xaa\xbb\xcc\xdd",
        random_key=fixed_key,
    )
    assert xg1 == xg2
    dec = decode_xgnarly(xg1)
    assert dec["fields"][12] == 10
    assert dec["fields"][13] == 5
    assert dec["fields"][14] == (65 << 16) | 0x1234
    assert dec["fields"][15] == 0xAABBCCDD


def test_async_sign_and_closed_signer():
    s = Signer(UA)
    before = s._counters["totalFetchRequests"]
    url = "https://www.tiktok.com/api/post/item_list/?aid=1988&msToken=X"
    signed = asyncio.run(s.asign(url))
    assert "X-Bogus=" in signed and "X-Gnarly=" in signed
    assert s._counters["totalFetchRequests"] == before + 1

    for _ in range(30):
        s.sign(url)
    assert s.ping() is True

    s.close()
    assert s.ping() is False
    with pytest.raises(SignerError):
        s.sign(url)
