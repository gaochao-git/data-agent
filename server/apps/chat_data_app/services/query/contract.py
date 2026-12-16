"""查询层契约（兼容重导出）：公共实现见 ``utils.query_contract``。"""

from __future__ import annotations

from utils.query_contract import QueryResult, QuerySource, QuerySpec, normalize_member_result

__all__ = ["QueryResult", "QuerySource", "QuerySpec", "normalize_member_result"]
