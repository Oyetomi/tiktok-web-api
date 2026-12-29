"""Pydantic models for TikTok web API objects.

Models use defensive coercion so upstream TikTok schema drift (e.g. stringified
integers in `statsV2`, numeric IDs sent as ints, or `null` in place of empty
strings/lists) degrades cleanly instead of raising `ValidationError`.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Annotated, Any, Generic, TypeVar
from urllib.parse import quote

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

T = TypeVar("T")


def _coerce_str(v: Any) -> str:
    if v is None:
        return ""
    return v if isinstance(v, str) else str(v)


def _coerce_opt_str(v: Any) -> str | None:
    if v is None:
        return None
    return v if isinstance(v, str) else str(v)


def _coerce_int(v: Any) -> int:
    if v is None or v == "":
        return 0
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(v)
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return 0
        try:
            return int(s)
        except ValueError:
            try:
                return int(float(s))
            except ValueError:
                return 0
    return 0


def _coerce_opt_int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    return _coerce_int(v)


def _coerce_bool(v: Any) -> bool:
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes")
    return bool(v)


def _coerce_str_list(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v if x is not None]
    return []


CoercedStr = Annotated[str, BeforeValidator(_coerce_str)]
OptStr = Annotated[str | None, BeforeValidator(_coerce_opt_str)]
CoercedInt = Annotated[int, BeforeValidator(_coerce_int)]
OptInt = Annotated[int | None, BeforeValidator(_coerce_opt_int)]
CoercedBool = Annotated[bool, BeforeValidator(_coerce_bool)]
CoercedStrList = Annotated[list[str], BeforeValidator(_coerce_str_list)]


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class UserStats(_Base):
    follower_count: CoercedInt = Field(0, alias="followerCount")
    following_count: CoercedInt = Field(0, alias="followingCount")
    heart_count: CoercedInt = Field(0, alias="heartCount")
    video_count: CoercedInt = Field(0, alias="videoCount")
    digg_count: CoercedInt = Field(0, alias="diggCount")
    friend_count: CoercedInt = Field(0, alias="friendCount")


class User(_Base):
    id: CoercedStr = ""
    short_id: OptStr = Field(None, alias="shortId")
    unique_id: CoercedStr = Field("", alias="uniqueId")
    nickname: CoercedStr = ""
    sec_uid: CoercedStr = Field("", alias="secUid")
    avatar_thumb: OptStr = Field(None, alias="avatarThumb")
    avatar_medium: OptStr = Field(None, alias="avatarMedium")
    avatar_larger: OptStr = Field(None, alias="avatarLarger")
    signature: CoercedStr = ""
    bio_link: OptStr = None
    verified: CoercedBool = False
    private_account: CoercedBool = Field(False, alias="privateAccount")
    region: OptStr = None
    is_under_age_18: CoercedBool = Field(False, alias="isUnderAge18")
    create_time: OptInt = Field(None, alias="createTime")
    relation: OptInt = None
    """How you relate to this account: 0 none, 1 following, 2 both follow, 3 requested, 4 blocked."""
    stats: UserStats | None = None

    @property
    def url(self) -> str:
        return f"https://www.tiktok.com/@{self.unique_id}"


class VideoStats(_Base):
    digg_count: CoercedInt = Field(0, alias="diggCount")
    share_count: CoercedInt = Field(0, alias="shareCount")
    comment_count: CoercedInt = Field(0, alias="commentCount")
    play_count: CoercedInt = Field(0, alias="playCount")
    collect_count: CoercedInt = Field(0, alias="collectCount")
    repost_count: CoercedInt = Field(0, alias="repostCount")


class SubtitleInfo(_Base):
    language_id: CoercedStr = Field("", alias="LanguageID")
    language: CoercedStr = Field("", alias="LanguageCodeName")
    url: CoercedStr = Field("", alias="Url")
    format: CoercedStr = Field("", alias="Format")
    source: CoercedStr = Field("", alias="Source")


class VideoMeta(_Base):
    height: CoercedInt = 0
    width: CoercedInt = 0
    duration: CoercedInt = 0
    ratio: OptStr = None
    cover: OptStr = None
    origin_cover: OptStr = Field(None, alias="originCover")
    dynamic_cover: OptStr = Field(None, alias="dynamicCover")
    play_addr: OptStr = Field(None, alias="playAddr")
    download_addr: OptStr = Field(None, alias="downloadAddr")
    play_urls: CoercedStrList = Field(default_factory=list)
    subtitles: list[SubtitleInfo] = Field(default_factory=list)
    bitrate: CoercedInt = 0
    format: OptStr = None


class Music(_Base):
    id: CoercedStr = ""
    title: CoercedStr = ""
    play_url: OptStr = Field(None, alias="playUrl")
    cover_thumb: OptStr = Field(None, alias="coverThumb")
    cover_medium: OptStr = Field(None, alias="coverMedium")
    cover_large: OptStr = Field(None, alias="coverLarge")
    author_name: OptStr = Field(None, alias="authorName")
    duration: CoercedInt = 0
    original: CoercedBool = False


class Hashtag(_Base):
    id: CoercedStr = ""
    name: CoercedStr = Field("", alias="hashtagName")
    title: OptStr = None
    desc: CoercedStr = ""


class HashtagStats(_Base):
    video_count: CoercedInt = Field(0, alias="videoCount")
    view_count: CoercedInt = Field(0, alias="viewCount")


class HashtagDetail(_Base):
    hashtag: Hashtag = Field(default_factory=lambda: Hashtag.model_validate({}))
    stats: HashtagStats = Field(default_factory=lambda: HashtagStats.model_validate({}))


class Effect(_Base):
    """A filter or effect. On a `Video`, only `id` and `name` are filled in."""

    id: CoercedStr = ""
    name: CoercedStr = ""
    desc: CoercedStr = ""
    icon_url: OptStr = None
    video_count: CoercedInt = 0
    view_count: CoercedInt = 0
    create_time: CoercedInt = 0
    creator: User | None = None  # None for TikTok's own effects

    @property
    def url(self) -> str:
        title = quote(re.sub(r"\W+", "-", self.name).strip("-") or "effect")
        return f"https://www.tiktok.com/effect/{title}-{self.id}"


class ExploreCategory(_Base):
    """Category entry from `/api/explore/category_list/` (live-verified 2026-12-29)."""

    type: CoercedInt = 0
    name: CoercedStr = ""
    text: CoercedStr = ""


class Playlist(_Base):
    """Playlist/mix entry from `/api/user/playlist/` (`playList[]`, live-verified 2026-12-29)."""

    id: CoercedStr = ""
    name: CoercedStr = ""
    cover: OptStr = None
    video_count: CoercedInt = Field(0, alias="videoCount")
    creator: User | None = None


class Collection(_Base):
    """A folder of saved videos (`/api/user/collection_list/`)."""

    id: CoercedStr = Field("", alias="collectionId")
    name: CoercedStr = ""
    cover: OptStr = None
    video_count: CoercedInt = Field(0, alias="total")
    is_public: CoercedBool = False


class AnalyticsPoint(_Base):
    """One day (or hour) of a figure. `value` is None while TikTok is still counting it."""

    time: datetime
    value: int | float | None = None


class AnalyticsSeries(_Base):
    """A figure over time, oldest first. `total` is None where adding up days would mislead."""

    points: list[AnalyticsPoint] = Field(default_factory=list)
    total: int | float | None = None


class AnalyticsShare(_Base):
    """One slice of a breakdown. `share` runs from 0 to 1."""

    name: CoercedStr = ""
    share: float = 0.0


class AccountAnalytics(_Base):
    """Your account's figures for a period. `unavailable` says why a figure is missing.

    `reached_viewers` counts each viewer once per day; `follower_history` is the follower count
    at the end of each day.
    """

    days: int = 7
    followers: OptInt = None
    views: AnalyticsSeries = Field(default_factory=AnalyticsSeries)
    profile_views: AnalyticsSeries = Field(default_factory=AnalyticsSeries)
    likes: AnalyticsSeries = Field(default_factory=AnalyticsSeries)
    comments: AnalyticsSeries = Field(default_factory=AnalyticsSeries)
    shares: AnalyticsSeries = Field(default_factory=AnalyticsSeries)
    reached_viewers: AnalyticsSeries = Field(default_factory=AnalyticsSeries)
    follower_history: AnalyticsSeries = Field(default_factory=AnalyticsSeries)
    traffic_sources: list[AnalyticsShare] = Field(default_factory=list)
    follower_genders: list[AnalyticsShare] = Field(default_factory=list)
    follower_ages: list[AnalyticsShare] = Field(default_factory=list)
    follower_countries: list[AnalyticsShare] = Field(default_factory=list)
    unavailable: dict[str, str] = Field(default_factory=dict)


class SearchSuggestion(_Base):
    """Autocomplete suggestion from `/api/search/general/preview/` (`sug_list[]`)."""

    content: CoercedStr = ""
    group_id: CoercedStr = ""
    words_source: CoercedStr = ""
    lang: CoercedStr = ""
    is_personalized: CoercedBool = False


class LiveGift(_Base):
    """Gift catalog entry from `webcast.tiktok.com/webcast/gift/list/` (live-verified 2026-12-29)."""

    id: CoercedInt = 0
    name: CoercedStr = ""
    diamond_count: CoercedInt = 0
    describe: CoercedStr = ""
    type: CoercedInt = 0
    combo: CoercedBool = False
    icon_url: OptStr = None


class LiveRoom(_Base):
    """TikTok LIVE room snapshot (from `/api-live/user/room/`, `/api/search/live/full/`,
    or `webcast.tiktok.com/webcast/room/info/`, live-verified 2026-12-29).

    Status codes observed live: `2` = live, `4` = offline/ended.
    """

    room_id: CoercedStr = ""
    title: CoercedStr = ""
    status: CoercedInt = 0
    viewer_count: CoercedInt = 0
    enter_count: CoercedInt = 0
    start_time: CoercedInt = 0
    cover_url: OptStr = None
    hls_url: OptStr = None
    flv_urls: dict[str, str] = Field(default_factory=dict)
    stream_qualities: dict[str, dict[str, str]] = Field(default_factory=dict)
    owner: User | None = None

    @property
    def is_live(self) -> bool:
        return self.status == 2

    @property
    def url(self) -> str:
        if self.owner and self.owner.unique_id:
            return f"https://www.tiktok.com/@{self.owner.unique_id}/live"
        return ""

    @property
    def created_at(self) -> datetime | None:
        if not self.start_time:
            return None
        return datetime.fromtimestamp(self.start_time, tz=timezone.utc)


class Video(_Base):
    id: CoercedStr = ""
    desc: CoercedStr = ""
    create_time: CoercedInt = Field(0, alias="createTime")
    author: User = Field(default_factory=lambda: User.model_validate({}))
    music: Music | None = None
    video: VideoMeta | None = None
    stats: VideoStats | None = None
    hashtags: list[Hashtag] = Field(default_factory=list)
    effects: list[Effect] = Field(default_factory=list)  # only from `video_info`; lists don't say
    images: CoercedStrList = Field(default_factory=list)
    image_title: CoercedStr = ""
    is_ad: CoercedBool = Field(False, alias="isAd")
    duet_enabled: CoercedBool = Field(True, alias="duetEnabled")
    stitch_enabled: CoercedBool = Field(True, alias="stitchEnabled")
    secret: CoercedBool = False
    for_friend: CoercedBool = Field(False, alias="forFriend")
    is_pinned: CoercedBool = Field(False, alias="isPinnedItem")
    location_created: OptStr = Field(None, alias="locationCreated")

    @property
    def is_photo(self) -> bool:
        return bool(self.images)

    @property
    def url(self) -> str:
        kind = "photo" if self.is_photo else "video"
        return f"https://www.tiktok.com/@{self.author.unique_id}/{kind}/{self.id}"

    @property
    def created_at(self) -> datetime | None:
        if not self.create_time:
            return None
        return datetime.fromtimestamp(self.create_time, tz=timezone.utc)


class Comment(_Base):
    cid: CoercedStr = ""
    text: CoercedStr = ""
    aweme_id: CoercedStr = Field("", alias="aweme_id")
    create_time: CoercedInt = Field(0, alias="create_time")
    digg_count: CoercedInt = Field(0, alias="digg_count")
    reply_comment_total: CoercedInt = Field(0, alias="reply_comment_total")
    user: User | None = None
    user_digged: CoercedInt = Field(0, alias="user_digged")

    @property
    def created_at(self) -> datetime | None:
        if not self.create_time:
            return None
        return datetime.fromtimestamp(self.create_time, tz=timezone.utc)


class ActionResult(_Base):
    """Typed wrapper around TikTok write-action JSON responses (`status_code`, `status_msg`)."""

    ok: bool
    status_code: CoercedInt = 0
    status_msg: CoercedStr = ""
    raw: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_raw(cls, data: dict[str, Any]) -> ActionResult:
        raw_code = data.get("status_code")
        if raw_code is None:
            raw_code = data.get("statusCode", 0)
        code = _coerce_int(raw_code)
        msg = _coerce_str(data.get("status_msg") or data.get("statusMsg") or "")
        return cls(ok=(code == 0), status_code=code, status_msg=msg, raw=dict(data))


class Page(_Base, Generic[T]):
    """Cursor-paginated result envelope."""

    items: list[T] = Field(default_factory=list)
    cursor: OptInt = 0
    has_more: CoercedBool = Field(False, alias="hasMore")
    total: OptInt = None


class VideoAnalytics(_Base):
    """Figures for one of your own posts. `unavailable` says why a figure is missing."""

    video: Video
    views: OptInt = None
    total_watch_seconds: float | None = None
    average_watch_seconds: float | None = None
    finish_rate: float | None = None
    new_followers: OptInt = None
    view_history: AnalyticsSeries = Field(default_factory=AnalyticsSeries)
    traffic_sources: list[AnalyticsShare] = Field(default_factory=list)
    search_terms: list[AnalyticsShare] = Field(default_factory=list)
    viewer_genders: list[AnalyticsShare] = Field(default_factory=list)
    viewer_ages: list[AnalyticsShare] = Field(default_factory=list)
    viewer_countries: list[AnalyticsShare] = Field(default_factory=list)
    unavailable: dict[str, str] = Field(default_factory=dict)
