"""数据源组物理表目录（兼容重导出）：公共实现见 ``utils.table_catalog``。"""

from __future__ import annotations

from utils.table_catalog import get_group_table_async, get_group_table_catalog_async

__all__ = ["get_group_table_async", "get_group_table_catalog_async"]
