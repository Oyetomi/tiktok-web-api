"""Account Client mixin delegating to `ServiceRegistry.account`."""
from __future__ import annotations

from typing import Any

from ._base import _ClientMixinBase


class AccountMixin(_ClientMixinBase):
    def set_private(self, private: bool = True, *, check: bool = False) -> dict[str, Any]:
        """Make your account private, or public with `False`."""
        return self._services().account.set_private(private, check=check)

    def block(self, user: str, *, check: bool = False) -> dict[str, Any]:
        """Block a `@username` or `sec_uid`."""
        return self._services().account.block(user, check=check)

    def unblock(self, user: str, *, check: bool = False) -> dict[str, Any]:
        """Unblock a `@username` or `sec_uid`."""
        return self._services().account.unblock(user, check=check)

    def accept_follow_request(self, user: str, *, check: bool = False) -> dict[str, Any]:
        """Let a `@username` or numeric user ID follow your private account."""
        return self._services().account.accept_follow_request(user, check=check)

    def decline_follow_request(self, user: str, *, check: bool = False) -> dict[str, Any]:
        """Turn down a follow request from a `@username` or numeric user ID."""
        return self._services().account.decline_follow_request(user, check=check)
