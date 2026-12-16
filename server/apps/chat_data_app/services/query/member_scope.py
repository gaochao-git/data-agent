"""查询成员范围收敛（兼容重导出）：公共实现见 ``utils.query_access``。"""

from __future__ import annotations

from utils.query_access import apply_member_scope, authorized_member_ids

__all__ = ["apply_member_scope", "authorized_member_ids"]
