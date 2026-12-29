"""Unit tests for pure-HTTP login helpers and IDV 2FA challenge parsing."""
import json

from tiktokrapi.auth.http_login import (
    _classify_passport_error,
    _identifier_type_and_field,
    hash_region_identifier,
    parse_idv_challenge,
)
from tiktokrapi.exceptions import CaptchaRequired, LoginRateLimited, OTPError, WrongCredentials


def test_identifier_type_detection():
    assert _identifier_type_and_field("user@example.com") == (2, "email", "user@example.com")
    assert _identifier_type_and_field("+15551234567") == (1, "mobile", "+15551234567")
    assert _identifier_type_and_field("Khaby.Lame") == (3, "username", "khaby.lame")


def test_region_hash_is_64_hex():
    h = hash_region_identifier("user@example.com")
    assert len(h) == 64
    assert all(c in "0123456789abcdef" for c in h)


def test_parse_real_idv_decision_header():
    raw = json.dumps({
        "passport_ticket": "PPT_TEST_TICKET_12345",
        "need_replay": False,
        "extra": [
            {
                "type": 2,
                "info": "u***r@example.com",
                "is_default": False,
                "pseudo_id": "PID_TEST_12345",
                "is_rate_limited": False,
            }
        ],
        "code": 0,
        "version": "v2.0.0",
    })
    ch = parse_idv_challenge(raw, domain="web-sg.tiktok.com")
    assert ch is not None
    assert ch.passport_ticket == "PPT_TEST_TICKET_12345"
    assert ch.domain == "web-sg.tiktok.com"
    assert len(ch.channels) == 1
    assert ch.channels[0].kind == "email"
    assert ch.channels[0].info == "u***r@example.com"


def test_classify_passport_errors():
    idv_hdr = json.dumps({
        "passport_ticket": "PPT123",
        "extra": [{"type": 2, "info": "a***@b.com"}],
    })
    e1 = _classify_passport_error("2135", "", {"x-tt-verify-idv-decision-conf": idv_hdr})
    assert isinstance(e1, OTPError)
    assert e1.challenge.passport_ticket == "PPT123"

    assert isinstance(_classify_passport_error("7", "Maximum number of attempts reached.", {}), LoginRateLimited)
    assert isinstance(_classify_passport_error("1009", "Incorrect password", {}), WrongCredentials)
    assert isinstance(_classify_passport_error("1105", "Please complete captcha", {}), CaptchaRequired)


def test_apk_verified_email_2fa_xor_type_encoding():
    from tiktokrapi.auth.cipher import decode_credential, encode_credential

    # Verified from tiktok-48-4-2.apk (X.C48491FxM): type="24" XOR-0x05 -> "3731"
    encoded_type = encode_credential("24")
    assert encoded_type == "3731"
    assert decode_credential(encoded_type) == "24"


def test_qr_login_session_save_png(tmp_path):
    from tiktokrapi.auth.http_login import QRLoginSession

    png_bytes = b"\x89PNG\r\n\x1a\nFAKE_QR"
    qr = QRLoginSession(
        token="tok_123",
        qrcode_png=png_bytes,
        qrcode_url="https://www.tiktok.com/passport/web/scan_index/?token=tok_123",
        expire_time=1799000000,
    )
    out = qr.save_png(tmp_path / "qr.png")
    assert out.read_bytes() == png_bytes
