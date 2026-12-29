"""Pydantic models for TikTok web API objects."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class UserStats(_Base):
    follower_count: int = Field(0, alias="followerCount")
    following_count: int = Field(0, alias="followingCount")
    heart_count: int = Field(0, alias="heartCount")
    video_count: int = Field(0, alias="videoCount")
    digg_count: int = Field(0, alias="diggCount")
    friend_count: int = Field(0, alias="friendCount")


class User(_Base):
    id: str
    short_id: str | None = Field(None, alias="shortId")
    unique_id: str = Field(..., alias="uniqueId")
    nickname: str
    sec_uid: str = Field(..., alias="secUid")
    avatar_thumb: str | None = Field(None, alias="avatarThumb")
    avatar_medium: str | None = Field(None, alias="avatarMedium")
    avatar_larger: str | None = Field(None, alias="avatarLarger")
    signature: str | None = ""
    verified: bool = False
    private_account: bool = Field(False, alias="privateAccount")
    region: str | None = None
    is_under_age_18: bool = Field(False, alias="isUnderAge18")
    create_time: int | None = Field(None, alias="createTime")
    stats: UserStats | None = None

    @property
    def url(self) -> str:
        return f"https://www.tiktok.com/@{self.unique_id}"


class VideoStats(_Base):
    digg_count: int = Field(0, alias="diggCount")
    share_count: int = Field(0, alias="shareCount")
    comment_count: int = Field(0, alias="commentCount")
    play_count: int = Field(0, alias="playCount")
    collect_count: int = Field(0, alias="collectCount")
    repost_count: int = Field(0, alias="repostCount")


class SubtitleInfo(_Base):
    language_id: str = Field("", alias="LanguageID")
    language: str = Field("", alias="LanguageCodeName")
    url: str = Field("", alias="Url")
    format: str = Field("", alias="Format")
    source: str = Field("", alias="Source")


class VideoMeta(_Base):
    height: int = 0
    width: int = 0
    duration: int = 0
    ratio: str | None = None
    cover: str | None = None
    origin_cover: str | None = Field(None, alias="originCover")
    dynamic_cover: str | None = Field(None, alias="dynamicCover")
    play_addr: str | None = Field(None, alias="playAddr")
    download_addr: str | None = Field(None, alias="downloadAddr")
    play_urls: list[str] = Field(default_factory=list)
    subtitles: list[SubtitleInfo] = Field(default_factory=list)
    bitrate: int = 0
    format: str | None = None


class Music(_Base):
    id: str
    title: str
    play_url: str | None = Field(None, alias="playUrl")
    cover_thumb: str | None = Field(None, alias="coverThumb")
    cover_medium: str | None = Field(None, alias="coverMedium")
    cover_large: str | None = Field(None, alias="coverLarge")
    author_name: str | None = Field(None, alias="authorName")
    duration: int = 0
    original: bool = False


class Hashtag(_Base):
    id: str = ""
    name: str = Field("", alias="hashtagName")
    title: str | None = None


class Video(_Base):
    id: str
    desc: str = ""
    create_time: int = Field(0, alias="createTime")
    author: User
    music: Music | None = None
    video: VideoMeta | None = None
    stats: VideoStats | None = None
    hashtags: list[Hashtag] = []
    images: list[str] = Field(default_factory=list)
    image_title: str = ""
    is_ad: bool = Field(False, alias="isAd")
    duet_enabled: bool = Field(True, alias="duetEnabled")
    stitch_enabled: bool = Field(True, alias="stitchEnabled")
    secret: bool = False
    for_friend: bool = Field(False, alias="forFriend")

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
    cid: str
    text: str
    aweme_id: str = Field(..., alias="aweme_id")
    create_time: int = Field(0, alias="create_time")
    digg_count: int = Field(0, alias="digg_count")
    reply_comment_total: int = Field(0, alias="reply_comment_total")
    user: User | None = None
    user_digged: int = Field(0, alias="user_digged")


class Page(_Base):
    """Cursor-paginated result envelope."""
    items: list[Any] = []
    cursor: int | None = 0
    has_more: bool = Field(False, alias="hasMore")
    total: int | None = None
