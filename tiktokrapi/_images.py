"""Read the type and size of an image from its first bytes (stdlib only)."""
from __future__ import annotations

import struct


def _jpeg_rotated(exif: bytes) -> bool:
    """Whether the EXIF orientation turns the picture on its side, as phones do for portrait photos."""
    if not exif.startswith(b"Exif\0\0") or len(exif) < 14:
        return False
    tiff = exif[6:]
    order = "<" if tiff[:2] == b"II" else ">"
    try:
        start = struct.unpack_from(f"{order}I", tiff, 4)[0]
        for i in range(struct.unpack_from(f"{order}H", tiff, start)[0]):
            tag, _, _, value = struct.unpack_from(f"{order}HHIH", tiff, start + 2 + 12 * i)
            if tag == 0x0112:
                return 5 <= value <= 8
    except struct.error:
        pass
    return False


def _jpeg_size(data: bytes) -> tuple[int, int]:
    pos, rotated = 2, False
    while pos + 9 <= len(data) and data[pos] == 0xFF:
        marker = data[pos + 1]
        if marker == 0xFF:  # padding
            pos += 1
            continue
        length = struct.unpack_from(">H", data, pos + 2)[0]
        if marker == 0xE1:
            rotated = rotated or _jpeg_rotated(data[pos + 4 : pos + 2 + length])
        elif 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack_from(">HH", data, pos + 5)
            return (height, width) if rotated else (width, height)
        pos += 2 + length
    raise ValueError("damaged JPEG")


def _webp_size(data: bytes) -> tuple[int, int]:
    kind = data[12:16]
    if kind == b"VP8X":
        return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
    if kind == b"VP8L":
        bits = int.from_bytes(data[21:25], "little")
        return 1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF)
    if kind == b"VP8 ":
        width, height = struct.unpack_from("<HH", data, 26)
        return width & 0x3FFF, height & 0x3FFF
    raise ValueError("damaged WebP")


def image_info(data: bytes) -> tuple[str, int, int]:
    """`(mime type, width, height)` as displayed. Raises ValueError for anything but PNG, JPEG, or WebP."""
    try:
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            width, height = struct.unpack_from(">II", data, 16)
            mime = "image/png"
        elif data.startswith(b"\xff\xd8\xff"):
            width, height = _jpeg_size(data)
            mime = "image/jpeg"
        elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            width, height = _webp_size(data)
            mime = "image/webp"
        else:
            raise ValueError("not a PNG, JPEG, or WebP image")
    except struct.error:
        raise ValueError("damaged image") from None
    if not width or not height:
        raise ValueError("damaged image")
    return mime, width, height
