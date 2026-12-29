"""Effect (filter) Client mixin delegating to `ServiceRegistry.effects`."""
from __future__ import annotations

from collections.abc import Iterator

from ..types import Effect, Video
from ._base import _ClientMixinBase


class EffectMixin(_ClientMixinBase):
    def effect_info(self, effect: str) -> Effect:
        """Fetch an effect by ID or link: its name, creator, and how much it is used."""
        return self._services().effects.info(effect)

    def effect_videos(
        self, effect: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        """One page of videos that use an effect, given by ID or link."""
        return self._services().effects.videos(effect, count=count, cursor=cursor)

    def iter_effect_videos(
        self,
        effect: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over videos that use an effect."""
        return self._services().effects.iter_videos(
            effect, amount=amount, page_size=page_size, max_pages=max_pages
        )
