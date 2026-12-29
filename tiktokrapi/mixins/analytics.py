"""Analytics Client mixin delegating to `ServiceRegistry.analytics`."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ..types import AccountAnalytics, VideoAnalytics
from ._base import _ClientMixinBase


class AnalyticsMixin(_ClientMixinBase):
    def account_analytics(self, *, days: int = 7) -> AccountAnalytics:
        """Your account's views, followers, and audience over the last 7, 28, 60, or 365 days."""
        return self._services().analytics.account(days=days)

    def video_analytics(self, video_id_or_url: str) -> VideoAnalytics:
        """Views, watch time, traffic sources, and audience for one of your own posts."""
        return self._services().analytics.video(video_id_or_url)

    def insights(self, requests: Iterable[dict[str, Any]], *, tz_offset: int = 0) -> dict[str, Any]:
        """Ask for any TikTok Studio figures by name and get the raw JSON.

        Each request names one figure, e.g. `{"insigh_type": "vv_history", "days": 7, "end_days": 1}`
        (`insigh_type` is TikTok's spelling).
        """
        return self._services().analytics.insights(requests, tz_offset=tz_offset)
