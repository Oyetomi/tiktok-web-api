"""Pure-Python X-Bogus encoder and decoder.

Implements TikTok web's 21-byte (28-char custom base64) X-Bogus signature:
double-MD5 query/body digests, RC4+base64+MD5 user-agent digest, big-endian
epoch seconds, XOR checksum, outer RC4(0xFF) encryption, and custom alphabet.
"""
from __future__ import annotations

import base64
import hashlib
import struct
import time
from typing import Any

XBOGUS_ALPHABET = "Dkdpgh4ZKsQB80/Mfvw36XI1R25-WUAlEi7NLboqYTOPuzmFjJnryx9HVGcaStCe"
_LUT: dict[str, int] = {ch: idx for idx, ch in enumerate(XBOGUS_ALPHABET)}

_VERSION_BYTE = 64
_UA_RC4_KEY = b"\x00\x00\x00"
_OUTER_HEADER = b"\x02\xff"
_OUTER_RC4_KEY = b"\xff"


def _rc4(key: bytes, data: bytes) -> bytes:
    s = list(range(256))
    j = 0
    klen = len(key)
    for i in range(256):
        j = (j + s[i] + key[i % klen]) & 0xFF
        s[i], s[j] = s[j], s[i]
    i = 0
    j = 0
    out = bytearray(len(data))
    for idx, b in enumerate(data):
        i = (i + 1) & 0xFF
        j = (j + s[i]) & 0xFF
        s[i], s[j] = s[j], s[i]
        out[idx] = b ^ s[(s[i] + s[j]) & 0xFF]
    return bytes(out)


def _double_md5(data: bytes) -> bytes:
    return hashlib.md5(hashlib.md5(data).digest()).digest()


def _encode_custom_b64(data: bytes) -> str:
    alph = XBOGUS_ALPHABET
    out: list[str] = []
    for i in range(0, len(data), 3):
        n = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2]
        out.append(alph[(n >> 18) & 63])
        out.append(alph[(n >> 12) & 63])
        out.append(alph[(n >> 6) & 63])
        out.append(alph[n & 63])
    return "".join(out)


def _decode_custom_b64(token: str) -> bytes:
    if len(token) != 28:
        raise ValueError(f"expected 28-char X-Bogus token, got {len(token)}")
    out = bytearray()
    for i in range(0, 28, 4):
        n = (
            (_LUT[token[i]] << 18)
            | (_LUT[token[i + 1]] << 12)
            | (_LUT[token[i + 2]] << 6)
            | _LUT[token[i + 3]]
        )
        out.append((n >> 16) & 0xFF)
        out.append((n >> 8) & 0xFF)
        out.append(n & 0xFF)
    return bytes(out)


def encode_xbogus(
    query_string: str,
    user_agent: str,
    *,
    body: str = "",
    timestamp: int | None = None,
    canvas: int = 0,
) -> str:
    """Compute a 28-character `X-Bogus` parameter value."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    q_md5 = _double_md5(query_string.encode("utf-8"))
    b_md5 = _double_md5(body.encode("utf-8"))
    ua_b64 = base64.b64encode(_rc4(_UA_RC4_KEY, user_agent.encode("utf-8")))
    ua_md5 = hashlib.md5(ua_b64).digest()

    payload = bytearray(19)
    payload[0] = _VERSION_BYTE
    payload[1:4] = _UA_RC4_KEY
    payload[4:6] = q_md5[14:16]
    payload[6:8] = b_md5[14:16]
    payload[8:10] = ua_md5[14:16]
    struct.pack_into(">I", payload, 10, ts & 0xFFFFFFFF)
    struct.pack_into(">I", payload, 14, canvas & 0xFFFFFFFF)

    checksum = 0
    for b in payload[:18]:
        checksum ^= b
    payload[18] = checksum

    raw = _OUTER_HEADER + _rc4(_OUTER_RC4_KEY, bytes(payload))
    return _encode_custom_b64(raw)


def decode_xbogus(token: str) -> dict[str, Any]:
    """Decode a 28-character `X-Bogus` token and validate its XOR checksum."""
    raw = _decode_custom_b64(token)
    header = raw[:2]
    plain = _rc4(bytes([header[1]]), raw[2:])
    checksum = 0
    for b in plain[:18]:
        checksum ^= b
    return {
        "header": header,
        "version": plain[0],
        "ua_key": plain[1:4],
        "query_tail": plain[4:6],
        "body_tail": plain[6:8],
        "ua_tail": plain[8:10],
        "timestamp": struct.unpack_from(">I", plain, 10)[0],
        "canvas": struct.unpack_from(">I", plain, 14)[0],
        "checksum": plain[18],
        "checksum_ok": checksum == plain[18],
    }
