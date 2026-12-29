"""Unit tests for typed search extraction, username->sec_uid resolution, and auto-paginators."""
from tiktokrapi.extractors import extract_user
from tiktokrapi.mixins.search import SearchMixin
from tiktokrapi.mixins.user import UserMixin
from tiktokrapi.types import User


class _DummyUserClient(UserMixin):
    def __init__(self):
        self.detail_calls = 0
        self.post_pages = [
            (["v1", "v2"], 2, True),
            (["v3", "v4"], 4, False),
        ]
        self.page_idx = 0

    def user_detail(self, *, unique_id=None, sec_uid=None):
        self.detail_calls += 1
        return User(id="1", uniqueId=unique_id or "u", nickname="U", secUid="MS4wLjABAAAA_RESOLVED")

    def user_posts(self, sec_uid, *, count=16, cursor=0):
        out = self.post_pages[self.page_idx]
        self.page_idx += 1
        return out


class _DummySearchClient(SearchMixin):
    def search(self, keyword, *, cursor=0, count=12):
        return {
            "cursor": 12,
            "has_more": 0,
            "data": [
                {
                    "type": 1,
                    "item": {
                        "id": "7721813467463978271",
                        "desc": "cat video",
                        "createTime": 1778000000,
                        "author": {"id": "1", "uniqueId": "catfan", "nickname": "Cat", "secUid": "MS4wLj"},
                    },
                }
            ],
        }

    def search_users(self, keyword, *, cursor=0, count=12):
        return {
            "cursor": 10,
            "has_more": 1,
            "user_list": [
                {
                    "user_info": {
                        "uid": "99",
                        "unique_id": "khaby.lame",
                        "nickname": "Khaby",
                        "sec_uid": "MS4wLjABAAAA",
                        "follower_count": 162000000,
                        "avatar_thumb": {"url_list": ["https://cdn.example.com/a.jpg"]},
                    }
                }
            ],
        }


def test_resolve_sec_uid_passes_through_and_caches_usernames():
    c = _DummyUserClient()
    assert c._resolve_sec_uid("MS4wLjABAAAA_EXISTING") == "MS4wLjABAAAA_EXISTING"
    assert c.detail_calls == 0
    assert c._resolve_sec_uid("@khaby.lame") == "MS4wLjABAAAA_RESOLVED"
    assert c._resolve_sec_uid("KHABY.LAME") == "MS4wLjABAAAA_RESOLVED"
    assert c.detail_calls == 1


def test_iter_user_posts_respects_amount_and_exhausts():
    c = _DummyUserClient()
    assert list(c.iter_user_posts("@khaby.lame", amount=3)) == ["v1", "v2", "v3"]

    c2 = _DummyUserClient()
    assert list(c2.iter_user_posts("MS4wLjABAAAA_X", amount=0)) == ["v1", "v2", "v3", "v4"]


def test_search_videos_and_search_users_typed():
    c = _DummySearchClient()
    vids, cur, more = c.search_videos("cats")
    assert len(vids) == 1
    assert vids[0].author.unique_id == "catfan"
    assert cur == 12 and more is False

    users, ucur, umore = c.search_users_typed("khaby")
    assert len(users) == 1
    assert users[0].id == "99"
    assert users[0].stats.follower_count == 162000000
    assert users[0].avatar_thumb == "https://cdn.example.com/a.jpg"
    assert ucur == 10 and umore is True


def test_extract_user_builds_stats_from_search_flat_counts():
    u = extract_user({
        "uid": "42",
        "unique_id": "demo",
        "nickname": "Demo",
        "sec_uid": "MS4wLj",
        "follower_count": 500,
        "total_favorited": 12000,
    })
    assert u.stats is not None
    assert u.stats.follower_count == 500
    assert u.stats.heart_count == 12000


def test_user_posts_falls_back_to_creator_item_list():
    from types import SimpleNamespace

    from tiktokrapi.exceptions import SignatureError

    calls = []

    class _FakeHttp:
        def request(self, path, *, params=None, from_page="user", **_):
            calls.append((path, params))
            if path == "/api/post/item_list/":
                raise SignatureError("200 empty")
            return {
                "statusCode": 0,
                "hasMorePrevious": True,
                "itemList": [
                    {
                        "id": "7721813467463978271",
                        "desc": "fallback video",
                        "createTime": 1797874809,
                        "author": {"id": "1", "uniqueId": "khaby.lame", "nickname": "Khaby", "secUid": "MS4wLjABAAAA_X"},
                    }
                ],
            }

    class _Client(UserMixin):
        http = _FakeHttp()
        device = SimpleNamespace(app_language="en-US")

    c = _Client()
    vids, cursor, has_more = c.user_posts("MS4wLjABAAAA_X", count=5)
    assert [p for p, _ in calls] == ["/api/post/item_list/", "/api/creator/item_list/"]
    assert len(vids) == 1
    assert vids[0].id == "7721813467463978271"
    assert cursor == 1797874809 * 1000
    assert has_more is True
