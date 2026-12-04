"""Member permission resolution for the ChatData Query MCP."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Protocol

MOCK_MEMBER_PERMISSIONS_ENV = "MOCK_MEMBER_PERMISSIONS_JSON"


class MemberPermissionProvider(Protocol):
    """Resolve member IDs visible to one caller."""

    async def allowed_member_ids(
        self,
        *,
        user_id: str,
        user_name: str,
        datasource_id: str,
    ) -> frozenset[str] | None:
        """Return allowed members; ``None`` means defer to upstream authorization."""


@dataclass(frozen=True)
class MockMemberPermissionProvider:
    """Environment-backed provider used before the permission API is connected."""

    permissions: dict[str, frozenset[str]] | None

    async def allowed_member_ids(
        self,
        *,
        user_id: str,
        user_name: str,
        datasource_id: str,
    ) -> frozenset[str] | None:
        del datasource_id
        if self.permissions is None:
            return None
        for identity in (user_id, user_name):
            normalized = str(identity or "").strip()
            if normalized and normalized in self.permissions:
                return self.permissions[normalized]
        return self.permissions.get("*", frozenset())


def _parse_permissions(raw: str) -> dict[str, frozenset[str]]:
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError(f"{MOCK_MEMBER_PERMISSIONS_ENV} must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"{MOCK_MEMBER_PERMISSIONS_ENV} must be a JSON object")

    parsed: dict[str, frozenset[str]] = {}
    for raw_identity, raw_members in payload.items():
        identity = str(raw_identity or "").strip()
        if not identity or not isinstance(raw_members, list):
            raise RuntimeError(f"{MOCK_MEMBER_PERMISSIONS_ENV} values must be member ID arrays")
        members = frozenset(str(member or "").strip() for member in raw_members if str(member or "").strip())
        parsed[identity] = members
    return parsed


def load_member_permission_provider() -> MemberPermissionProvider:
    """Build the permission provider; replace this factory when the real API lands."""
    raw = str(os.getenv(MOCK_MEMBER_PERMISSIONS_ENV) or "").strip()
    return MockMemberPermissionProvider(permissions=None if not raw else _parse_permissions(raw))


__all__ = [
    "MOCK_MEMBER_PERMISSIONS_ENV",
    "MemberPermissionProvider",
    "MockMemberPermissionProvider",
    "load_member_permission_provider",
]
