"""Privacy settings: TikTok uses one set of numbers when publishing and another when changing a post."""
import inspect

import pytest

from tiktokrapi import Client, exceptions
from tiktokrapi.endpoints.interact import build_modify_visibility

PRIVACY = pytest.mark.parametrize(
    ("ours", "publishing", "changing"), [(0, 0, 1), (1, 2, 3), (2, 1, 2)], ids=["public", "friends", "private"])


class FakeSigner:
    ua = "UA"

    def sign(self, url, body="", **_):
        return url

    def close(self):
        pass


@PRIVACY
def test_publishing(ours, publishing, changing):
    cl = Client(signer=FakeSigner(), warmup=False)
    fields = dict.fromkeys(inspect.signature(cl._build_post_payload).parameters)
    fields.update(text="", video_id="v", creation_id="c", visibility=ours, schedule_time=0, poster_delay=0)
    info = cl._build_post_payload(**fields)["feature_common_info_list"][0]["privacy_setting_info"]
    assert info["visibility_type"] == publishing


@PRIVACY
def test_changing_a_published_post(ours, publishing, changing):
    assert build_modify_visibility("7001", visibility=ours).params["type"] == changing


def test_an_unknown_privacy_is_refused_before_anything_is_sent(tmp_path):
    with pytest.raises(ValueError, match="visibility must be"):
        build_modify_visibility("7001", visibility=3)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    with pytest.raises(exceptions.UploadError, match="visibility must be"):
        Client(signer=FakeSigner(), warmup=False, cookies={"sessionid": "x"}).upload(str(video), "", visibility=3)
