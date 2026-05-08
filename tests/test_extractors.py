"""Extractor unit tests — JSON shapes from real captures."""
from tiktokrapi.extractors import extract_comment, extract_user, extract_video


def test_user_minimal():
    u = extract_user({
        "user": {
            "id": "12345",
            "uniqueId": "khaby.lame",
            "nickname": "Khaby",
            "secUid": "MS4wLjA",
            "signature": "",
            "verified": True,
        },
        "stats": {
            "followerCount": 161000000,
            "followingCount": 100,
            "heartCount": 2500000000,
            "videoCount": 1500,
        },
    })
    assert u.id == "12345"
    assert u.unique_id == "khaby.lame"
    assert u.verified is True
    assert u.stats.follower_count == 161000000


def test_video_with_author_inline():
    v = extract_video({
        "id": "7636446646129216799",
        "desc": "test video",
        "createTime": 1778000000,
        "author": {
            "id": "12345",
            "uniqueId": "test",
            "nickname": "Test",
            "secUid": "MS4wLjA",
        },
        "video": {"width": 720, "height": 1280, "duration": 15, "playAddr": "https://..."},
        "stats": {"diggCount": 1000, "playCount": 50000, "commentCount": 50},
        "challenges": [{"id": "1", "hashtagName": "fyp"}],
    })
    assert v.id == "7636446646129216799"
    assert v.author.unique_id == "test"
    assert v.video.duration == 15
    assert v.stats.digg_count == 1000
    assert len(v.hashtags) == 1
    assert v.hashtags[0].name == "fyp"


def test_comment_with_user():
    c = extract_comment({
        "cid": "987",
        "text": "great",
        "aweme_id": "7636446646129216799",
        "create_time": 1778000000,
        "digg_count": 5,
        "user": {"id": "1", "uniqueId": "u1", "nickname": "U1", "secUid": "X"},
    })
    assert c.cid == "987"
    assert c.text == "great"
    assert c.user.unique_id == "u1"
