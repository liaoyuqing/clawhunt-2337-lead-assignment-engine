"""S2-IAM integration seam. The in-memory directory is the documented mock.

Real deployments replace it with an HTTP adapter that returns the same shape:
member status (active / on_leave / disabled) and max_holding.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Iterable, Protocol, Sequence

STATUS_ACTIVE = "active"
STATUS_ON_LEAVE = "on_leave"
STATUS_DISABLED = "disabled"


@dataclass(frozen=True)
class IamMember:
    user_id: uuid.UUID
    status: str = STATUS_ACTIVE
    max_holding: int | None = None
    display_name: str | None = None


class IamDirectory(Protocol):
    def get_members(self, org_id: uuid.UUID, user_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, IamMember]:
        ...


class InMemoryIamDirectory:
    """Single-tenant mock used by tests, the demo script and local runs."""

    def __init__(self, members: Iterable[IamMember] = (), *, default_max_holding: int = 20):
        self._members: dict[uuid.UUID, IamMember] = {member.user_id: member for member in members}
        self._default_max_holding = default_max_holding

    def add(
        self,
        user_id: uuid.UUID,
        *,
        status: str = STATUS_ACTIVE,
        max_holding: int | None = None,
        display_name: str | None = None,
    ) -> IamMember:
        member = IamMember(
            user_id=user_id,
            status=status,
            max_holding=self._default_max_holding if max_holding is None else max_holding,
            display_name=display_name,
        )
        self._members[user_id] = member
        return member

    def set_status(self, user_id: uuid.UUID, status: str, *, max_holding: int | None = None) -> IamMember:
        current = self._members[user_id]
        member = IamMember(
            user_id=user_id,
            status=status,
            max_holding=current.max_holding if max_holding is None else max_holding,
            display_name=current.display_name,
        )
        self._members[user_id] = member
        return member

    def get_members(self, org_id: uuid.UUID, user_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, IamMember]:
        return {user_id: self._members[user_id] for user_id in user_ids if user_id in self._members}

