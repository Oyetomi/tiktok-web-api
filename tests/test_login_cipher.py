"""Login body XOR cipher tests against captured Brave cURL."""
from tiktokrapi.auth.cipher import build_login_body, decode_credential, encode_credential


def test_encode_matches_known_username():
    # Known-good vector verified against captured Brave login XHR.
    assert encode_credential("alice123") == "64696c6660343736"


def test_encode_matches_known_password():
    # Known-good vector verified against captured Brave login XHR.
    assert encode_credential("Pass1234!") == "556476763437363124"


def test_roundtrip_handles_special_chars():
    for val in ["abc", "user@domain.com", "P@ssw0rd!", "测试", "@#$%^&*()"]:
        assert decode_credential(encode_credential(val)) == val


def test_body_has_required_fields():
    body = build_login_body("user1", "pass1", device_id="123")
    assert "mix_mode=1" in body
    assert "fixed_mix_mode=1" in body
    assert "aid=1459" in body
    assert "did=123" in body
    assert "is_sso=false" in body
