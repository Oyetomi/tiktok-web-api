"""Unit tests for ClientSettings, DeviceProfile, and URL/session helpers."""
import json

import pytest

from tiktokrapi.settings import ClientSettings, DeviceProfile
from tiktokrapi.utils import extract_video_id, load_session


def test_settings_dump_and_load_roundtrip(tmp_path):
    path = tmp_path / "settings.json"
    orig = ClientSettings(
        cookies={"sessionid": "abc", "msToken": "tok1", "s_v_web_id": "verify_123"},
        device=DeviceProfile.mobile_android(),
        device_id="7000000000000000001",
        verify_fp="verify_123",
        odin_id="999",
        proxy="http://127.0.0.1:8080",
        delay_range=(0.5, 1.5),
    )
    orig.dump(path)
    loaded = ClientSettings.load(path)
    assert loaded.cookies == orig.cookies
    assert loaded.device.os == "android"
    assert loaded.device.device_platform == "web_mobile"
    assert loaded.device_id == "7000000000000000001"
    assert loaded.verify_fp == "verify_123"
    assert loaded.odin_id == "999"
    assert loaded.proxy == "http://127.0.0.1:8080"
    assert loaded.delay_range == (0.5, 1.5)


def test_settings_load_cookie_editor_array(tmp_path):
    path = tmp_path / "session.json"
    path.write_text(json.dumps([
        {"name": "sessionid", "value": "S1", "domain": ".tiktok.com", "path": "/"},
        {"name": "s_v_web_id", "value": "verify_xyz", "domain": ".tiktok.com", "path": "/"},
    ]))
    loaded = ClientSettings.load(path)
    assert loaded.cookies == {"sessionid": "S1", "s_v_web_id": "verify_xyz"}
    assert loaded.verify_fp == "verify_xyz"
    assert load_session(path) == {"sessionid": "S1", "s_v_web_id": "verify_xyz"}


def test_settings_load_flat_cookie_dict(tmp_path):
    path = tmp_path / "flat.json"
    path.write_text(json.dumps({"sessionid": "S2", "msToken": "M2"}))
    loaded = ClientSettings.load(path)
    assert loaded.cookies == {"sessionid": "S2", "msToken": "M2"}
    assert load_session(path) == {"sessionid": "S2", "msToken": "M2"}


def test_device_profiles_are_isolated():
    d1 = DeviceProfile.desktop_mac()
    d2 = DeviceProfile.mobile_android()
    assert d1.os == "mac"
    assert d2.os == "android"
    assert d1.device_platform == "web_pc"
    assert d2.device_platform == "web_mobile"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("7721813467463978271", "7721813467463978271"),
        ("https://www.tiktok.com/@khaby.lame/video/7721813467463978271?is_from_webapp=1", "7721813467463978271"),
        ("https://www.tiktok.com/@user/photo/7721813467463978271", "7721813467463978271"),
    ],
)
def test_extract_video_id_valid(raw, expected):
    assert extract_video_id(raw) == expected


def test_extract_video_id_invalid():
    with pytest.raises(ValueError):
        extract_video_id("https://www.tiktok.com/@khaby.lame")
