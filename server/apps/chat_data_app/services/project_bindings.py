"""项目来源绑定键（业务域唯一事实源）。

``ProjectRuntimeContext.bindings`` 由内核原样透传，内核不解读键的业务含义；
键的声明方是本域的资产端口（``ChatDataProjectAssets.source_specs``），
读入口是本域的项目能力装配与资产渲染，两侧共用这里的常量，避免各写一份字符串。
"""

from __future__ import annotations

from collections.abc import Mapping

# 项目绑定的数据源组标识；空串表示目录型项目（未绑定数据源组）。
DATASOURCE_GROUP_BINDING = "datasource_group_id"


def bound_datasource_group_id(bindings: Mapping[str, str] | None) -> str:
    """读取项目绑定的数据源组标识；未绑定返回空串。"""
    return str((bindings or {}).get(DATASOURCE_GROUP_BINDING) or "").strip()


__all__ = ["DATASOURCE_GROUP_BINDING", "bound_datasource_group_id"]
