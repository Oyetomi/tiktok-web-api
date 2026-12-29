"""Pure-Python X-Gnarly encoder and decoder.

Implements the custom-alphabet base64, variable-round ChaCha-flavor XOR cipher,
fixed-width TLV payload framing, and checksum-indexed key embedding used by
TikTok web signing (`webmssdk` 1.0.0.368 / `5.1.3-ZTCA`).

Ported from JavaScript code based on `carcabot/tiktok-xgnarly-decoded`
(https://github.com/carcabot/tiktok-xgnarly-decoded), licensed under the MIT License:

    Copyright (c) 2026

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.
"""
from __future__ import annotations

import hashlib
import os
import struct
import time
from typing import Any

MAGIC_BYTE = 75  # 'K' = ((1 << 6) ^ (1 << 3) ^ 3) & 0xFF
BUILD_CONST = 2363850128
DEFAULT_VERSION = "5.1.3-ZTCA"
DEFAULT_SDK_VERSION = "1.0.0.368"

XGNARLY_ALPHABET = "u09tbS3UvgDEe6r-ZVMXzLpsAohTn7mdINQlW412GqBjfYiyk8JORCF5/xKHwacP="
_LUT: dict[str, int] = {ch: idx for idx, ch in enumerate(XGNARLY_ALPHABET[:64])}

SIGMA: tuple[int, int, int, int] = (
    1196819126,
    600974999,
    3863347763,
    1451689750,
)

FIELD_ORDER: tuple[int, ...] = (1, 13, 0, 8, 5, 4, 3, 2, 14, 7, 12, 11, 6, 10, 15, 9)
FIELD_INT_WIDTH: dict[int, int] = {
    0: 4,
    1: 2,
    2: 2,
    6: 4,
    7: 4,
    8: 4,
    11: 2,
    12: 2,
    13: 2,
    14: 4,
    15: 4,
}


def encode_base64(data: bytes | bytearray) -> str:
    """Encode bytes using X-Gnarly's permuted 64-character base64 alphabet."""
    alph = XGNARLY_ALPHABET
    out: list[str] = []
    n_bytes = len(data)
    i = 0
    while i + 3 <= n_bytes:
        n = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2]
        out.append(alph[(n >> 18) & 63])
        out.append(alph[(n >> 12) & 63])
        out.append(alph[(n >> 6) & 63])
        out.append(alph[n & 63])
        i += 3
    rem = n_bytes - i
    if rem == 1:
        n = data[i] << 16
        out.append(alph[(n >> 18) & 63])
        out.append(alph[(n >> 12) & 63])
        out.append("==")
    elif rem == 2:
        n = (data[i] << 16) | (data[i + 1] << 8)
        out.append(alph[(n >> 18) & 63])
        out.append(alph[(n >> 12) & 63])
        out.append(alph[(n >> 6) & 63])
        out.append("=")
    return "".join(out)


def decode_base64(text: str) -> bytes:
    """Decode an X-Gnarly custom-alphabet base64 string back to raw bytes."""
    clean = text.rstrip("=")
    out = bytearray()
    n_chars = len(clean)
    i = 0
    while i + 4 <= n_chars:
        n = (
            (_LUT[clean[i]] << 18)
            | (_LUT[clean[i + 1]] << 12)
            | (_LUT[clean[i + 2]] << 6)
            | _LUT[clean[i + 3]]
        )
        out.append((n >> 16) & 0xFF)
        out.append((n >> 8) & 0xFF)
        out.append(n & 0xFF)
        i += 4
    rem = n_chars - i
    if rem == 2:
        n = (_LUT[clean[i]] << 6) | _LUT[clean[i + 1]]
        out.append((n >> 4) & 0xFF)
    elif rem == 3:
        n = (_LUT[clean[i]] << 12) | (_LUT[clean[i + 1]] << 6) | _LUT[clean[i + 2]]
        out.append((n >> 10) & 0xFF)
        out.append((n >> 2) & 0xFF)
    return bytes(out)


def _rotl32(v: int, shift: int) -> int:
    return ((v << shift) | (v >> (32 - shift))) & 0xFFFFFFFF


def _quarter(s: list[int], a: int, b: int, c: int, d: int) -> None:
    s[a] = (s[a] + s[b]) & 0xFFFFFFFF
    s[d] = _rotl32(s[d] ^ s[a], 16)
    s[c] = (s[c] + s[d]) & 0xFFFFFFFF
    s[b] = _rotl32(s[b] ^ s[c], 12)
    s[a] = (s[a] + s[b]) & 0xFFFFFFFF
    s[d] = _rotl32(s[d] ^ s[a], 8)
    s[c] = (s[c] + s[d]) & 0xFFFFFFFF
    s[b] = _rotl32(s[b] ^ s[c], 7)


def chacha_block(initial: list[int], rounds: int) -> list[int]:
    """Generate one 16-word (64-byte) keystream block with `rounds` alternating passes."""
    s = initial.copy()
    r = 0
    while r < rounds:
        _quarter(s, 0, 4, 8, 12)
        _quarter(s, 1, 5, 9, 13)
        _quarter(s, 2, 6, 10, 14)
        _quarter(s, 3, 7, 11, 15)
        r += 1
        if r >= rounds:
            break
        _quarter(s, 0, 5, 10, 15)
        _quarter(s, 1, 6, 11, 12)
        _quarter(s, 2, 7, 12, 13)
        _quarter(s, 3, 4, 13, 14)
        r += 1
    return [(s[i] + initial[i]) & 0xFFFFFFFF for i in range(16)]


def derive_rounds(key_words: list[int] | tuple[int, ...]) -> int:
    """Derive per-call ChaCha round count in `[5, 20]` from the 12 key words."""
    r = 0
    for w in key_words:
        r = (r + (w & 15)) & 15
    return r + 5


def chacha_xor(buf: bytearray, key_words: list[int] | tuple[int, ...], rounds: int) -> bytearray:
    """XOR-encrypt or decrypt `buf` in place using the custom ChaCha stream."""
    if len(key_words) != 12:
        raise ValueError(f"expected 12 key words, got {len(key_words)}")
    state = [*SIGMA, *key_words]
    total = len(buf)
    for off in range(0, total, 64):
        stream_words = chacha_block(state, rounds)
        state[12] = (state[12] + 1) & 0xFFFFFFFF
        stream_bytes = struct.pack("<16I", *stream_words)
        lim = min(64, total - off)
        for i in range(lim):
            buf[off + i] ^= stream_bytes[i]
    return buf


def _int_to_fixed_bytes(value: int, width: int) -> bytes:
    if value < 0:
        raise ValueError(f"expected non-negative int, got {value}")
    mask = (1 << (8 * width)) - 1
    return (value & mask).to_bytes(width, "big")


def encode_payload(fields: dict[int, int | str]) -> bytes:
    """Serialize the 16 TLV fields in fixed wire order with computed XOR header (field 0)."""
    xor_header = 0
    for k in FIELD_ORDER:
        if k == 0:
            continue
        v = fields[k]
        if isinstance(v, int):
            xor_header = (xor_header ^ v) & 0xFFFFFFFF
    fields_with_0: dict[int, int | str] = {**fields, 0: xor_header}

    out = bytearray([len(FIELD_ORDER)])
    for k in FIELD_ORDER:
        v = fields_with_0[k]
        if isinstance(v, int):
            width = FIELD_INT_WIDTH.get(k)
            if width is None:
                raise ValueError(f"no fixed integer width for field {k}")
            value_bytes = _int_to_fixed_bytes(v, width)
        elif isinstance(v, str):
            value_bytes = v.encode("utf-8")
        else:
            raise TypeError(f"unsupported field {k} type: {type(v).__name__}")
        out.append(k & 0xFF)
        out.append((len(value_bytes) >> 8) & 0xFF)
        out.append(len(value_bytes) & 0xFF)
        out.extend(value_bytes)
    return bytes(out)


def decode_payload(data: bytes | bytearray) -> dict[int, int | str]:
    """Decode a plaintext TLV payload back into `{field_id: int | str}`."""
    fields: dict[int, int | str] = {}
    n = len(data)
    if n == 0:
        return fields
    count = data[0]
    pos = 1
    parsed = 0
    while pos + 3 <= n and parsed < count:
        key = data[pos]
        length = (data[pos + 1] << 8) | data[pos + 2]
        pos += 3
        if pos + length > n:
            break
        raw = bytes(data[pos : pos + length])
        pos += length
        if length <= 4:
            fields[key] = int.from_bytes(raw, "big")
        else:
            fields[key] = raw.decode("utf-8", errors="replace")
        parsed += 1
    return fields


def _md5_hex(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def encode_xgnarly(
    query_string: str,
    body: str,
    user_agent: str,
    counters: dict[str, int] | None = None,
    *,
    ubcode: int = 4,
    sdk_version: str = DEFAULT_SDK_VERSION,
    timestamp_ms: int | None = None,
    random_low16: bytes | None = None,
    random_32: bytes | None = None,
    random_key: bytes | None = None,
) -> str:
    """Build an `X-Gnarly` query parameter value for a TikTok web request."""
    ts = int(time.time() * 1000) if timestamp_ms is None else int(timestamp_ms)
    ctr = counters or {}

    r14 = os.urandom(2) if random_low16 is None else bytes(random_low16)
    if len(r14) != 2:
        raise ValueError("random_low16 must be exactly 2 bytes")
    field14 = (65 << 16) | (r14[0] << 8) | r14[1]

    r15 = os.urandom(4) if random_32 is None else bytes(random_32)
    if len(r15) != 4:
        raise ValueError("random_32 must be exactly 4 bytes")
    field15 = int.from_bytes(r15, "big")

    total_reqs = int(ctr.get("totalXHRRequests", 0)) + int(ctr.get("totalFetchRequests", 0))
    intercepted_reqs = int(ctr.get("interceptedXHRRequests", 0)) + int(
        ctr.get("interceptedFetchRequests", 0)
    )

    fields: dict[int, int | str] = {
        1: 65,
        2: int(ubcode),
        3: _md5_hex(query_string),
        4: _md5_hex(body),
        5: _md5_hex(user_agent),
        6: ts // 1000,
        7: BUILD_CONST,
        8: ts % 0x80000000,
        9: DEFAULT_VERSION,
        10: sdk_version,
        11: 1,
        12: total_reqs,
        13: intercepted_reqs,
        14: field14,
        15: field15,
    }

    plaintext = encode_payload(fields)
    key_bytes = os.urandom(48) if random_key is None else bytes(random_key)
    if len(key_bytes) != 48:
        raise ValueError("random_key must be exactly 48 bytes")
    key_words = list(struct.unpack("<12I", key_bytes))
    rounds = derive_rounds(key_words)

    cipher = bytearray(plaintext)
    chacha_xor(cipher, key_words, rounds)

    mod = len(cipher) + 1
    insert_pos = (sum(key_bytes) + sum(cipher)) % mod

    out = bytearray(1 + len(cipher) + 48)
    out[0] = MAGIC_BYTE
    out[1 : 1 + insert_pos] = cipher[:insert_pos]
    out[1 + insert_pos : 1 + insert_pos + 48] = key_bytes
    out[1 + insert_pos + 48 :] = cipher[insert_pos:]
    return encode_base64(out)


def decode_xgnarly(token: str) -> dict[str, Any]:
    """Decode an `X-Gnarly` token into `{fields, key_start, rounds, key}`."""
    buf = decode_base64(token)
    if not buf or buf[0] != MAGIC_BYTE:
        got = buf[0] if buf else None
        raise ValueError(f"bad magic byte: expected {MAGIC_BYTE} ('K'), got {got}")

    key_len = 48
    inner = len(buf) - 1
    if inner < key_len + 4:
        raise ValueError("payload too short")
    cipher_len = inner - key_len

    for key_start in range(cipher_len + 1):
        key_bytes = buf[1 + key_start : 1 + key_start + key_len]
        cipher = bytearray(cipher_len)
        cipher[:key_start] = buf[1 : 1 + key_start]
        cipher[key_start:] = buf[1 + key_start + key_len :]

        key_words = list(struct.unpack("<12I", key_bytes))
        rounds = derive_rounds(key_words)
        chacha_xor(cipher, key_words, rounds)

        if len(cipher) < 4:
            continue
        count = cipher[0]
        if count < 10 or count > 25:
            continue
        first_key = cipher[1]
        if first_key > 30:
            continue
        first_len = (cipher[2] << 8) | cipher[3]
        if first_len == 0 or first_len > 64:
            continue

        fields = decode_payload(cipher)
        version = fields.get(9)
        if not isinstance(version, str) or not version.startswith("5."):
            continue

        return {
            "fields": fields,
            "key_start": key_start,
            "rounds": rounds,
            "key": key_bytes,
        }

    raise ValueError("could not recover plaintext at any key_start position")
