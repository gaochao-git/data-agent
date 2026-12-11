"""项目业务绑定键（单一事实源）。

项目运行上下文以 ``bindings: Mapping[str, str]`` 承载业务绑定：内核契约只声明
"有绑定"，不出现具体业务词汇。键名的生产方是项目管理层，消费方是业务能力实现，
两侧共享同一常量，避免各写一份字符串导致口径漂移。
"""

from __future__ import annotations

# 项目绑定的数据源组标识；空串表示目录型项目（未绑定数据源组）。
DATASOURCE_GROUP_BINDING = "datasource_group_id"

__all__ = ["DATASOURCE_GROUP_BINDING"]
