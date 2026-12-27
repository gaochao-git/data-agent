"""子图中间件组装顺序守卫。

``SUBAGENT_MIDDLEWARE_CANONICAL_ORDER`` 是子图唯一权威顺序表；本测试枚举
控制/审批/租约围栏的启用组合，断言装配结果与规范顺序表过滤后逐一一致。
位置约束不再靠 ``_compile_subagent`` 里的 insert/append 保证。
"""

from itertools import product
from types import SimpleNamespace

import pytest

from apps.agent_app.agent_core.agent_runtime import MIDDLEWARE_CANONICAL_ORDER
from apps.agent_app.agent_core.middleware.assembly import assemble_middleware
from apps.agent_app.agent_core.middleware.subagent_assembly import (
    SUBAGENT_MIDDLEWARE_CANONICAL_ORDER,
    assemble_subagent_middleware,
)

_MANDATORY_NAMES = [
    "ProjectPermissionMiddleware",
    "ImageInjectionMiddleware",
    "ContextCompressionMiddleware",
    "ContextUsageMiddleware",
    "SkillPrerequisiteMiddleware",
    "ToolTimingMiddleware",
    "ToolCallNameNormalizerMiddleware",
    "ToolResultMiddleware",
    "ToolErrorMiddleware",
]

_OPTIONAL_NAMES = {
    "control": "SubagentControlMiddleware",
    "approval": "ToolApprovalMiddleware",
    "fence": "ToolExecutionFenceMiddleware",
    "mcp_load": "MCPToolLoadMiddleware",
}

# 工具执行链上主图/子图必须一致的相对顺序。压缩/用量/图片/归一化等
# before_model/wrap_model_call 中间件不参与这条断言：它们与 ToolTiming 等
# wrap_tool_call 中间件没有共同阶段，不能因为整表顺序不同就判为漂移。
_SHARED_TOOL_POLICY_ORDER = (
    "ToolExecutionFenceMiddleware",
    "MCPToolLoadMiddleware",
    "ProjectPermissionMiddleware",
    "SkillPrerequisiteMiddleware",
    "ToolApprovalMiddleware",
    "ToolTimingMiddleware",
    "ToolResultMiddleware",
    "ToolErrorMiddleware",
)


def _assemble(
    *,
    control: bool = False,
    approval: bool = False,
    fence: bool = False,
    mcp_load: bool = False,
) -> list:
    dynamic = {
        "control": control,
        "approval": approval,
        "fence": fence,
        "mcp_load": mcp_load,
    }
    slots = {name: (SimpleNamespace(name=name) if dynamic[key] else None) for key, name in _OPTIONAL_NAMES.items()}
    return assemble_subagent_middleware(
        [],
        context_compression_middleware=SimpleNamespace(name="ContextCompressionMiddleware"),
        context_usage_middleware=SimpleNamespace(name="ContextUsageMiddleware"),
        image_injection_middleware=SimpleNamespace(name="ImageInjectionMiddleware"),
        control_middleware=slots["SubagentControlMiddleware"],
        approval_middleware=slots["ToolApprovalMiddleware"],
        execution_fence_middleware=slots["ToolExecutionFenceMiddleware"],
        mcp_tool_load_middleware=slots["MCPToolLoadMiddleware"],
    )


def _expected_names(enabled: set[str]) -> list[str]:
    present = enabled | set(_MANDATORY_NAMES)
    return [name for name in SUBAGENT_MIDDLEWARE_CANONICAL_ORDER if name in present]


def test_canonical_order_covers_every_subagent_slot():
    covered = set(_OPTIONAL_NAMES.values()) | set(_MANDATORY_NAMES)
    assert covered == set(SUBAGENT_MIDDLEWARE_CANONICAL_ORDER), (
        "SUBAGENT_MIDDLEWARE_CANONICAL_ORDER 与实际槽位不一致："
        f"缺失={covered - set(SUBAGENT_MIDDLEWARE_CANONICAL_ORDER)}, "
        f"多余={set(SUBAGENT_MIDDLEWARE_CANONICAL_ORDER) - covered}"
    )


def test_assembled_order_matches_canonical_order_for_all_combinations():
    for control, approval, fence, mcp_load in product([False, True], repeat=4):
        if approval and not control:
            # 审批只在控制中间件启用（可中断后台任务）时才有意义。
            continue
        flags = {
            "control": control,
            "approval": approval,
            "fence": fence,
            "mcp_load": mcp_load,
        }
        enabled = {name for key, name in _OPTIONAL_NAMES.items() if flags[key]}
        middleware = _assemble(
            control=control,
            approval=approval,
            fence=fence,
            mcp_load=mcp_load,
        )
        actual = [getattr(item, "name", "") for item in middleware]
        assert actual == _expected_names(enabled), (
            f"组合 control={control} approval={approval} fence={fence} 的组装顺序与规范表不符: {actual}"
        )


def test_execution_fence_is_outermost_when_enabled():
    middleware = _assemble(fence=True)
    assert getattr(middleware[0], "name", "") == "ToolExecutionFenceMiddleware"


def test_mcp_load_precedes_tool_approval():
    middleware = _assemble(approval=True, mcp_load=True)
    names = [getattr(item, "name", "") for item in middleware]
    assert names.index("MCPToolLoadMiddleware") < names.index("ToolApprovalMiddleware")


def test_skill_prerequisite_precedes_tool_approval():
    middleware = _assemble(approval=True)
    names = [getattr(item, "name", "") for item in middleware]
    assert names.index("SkillPrerequisiteMiddleware") < names.index("ToolApprovalMiddleware")


def test_shared_tool_policy_order_matches_main():
    """共享工具策略链在主图/子图必须保持同一相对顺序。"""
    assert all(name in MIDDLEWARE_CANONICAL_ORDER for name in _SHARED_TOOL_POLICY_ORDER)
    assert all(name in SUBAGENT_MIDDLEWARE_CANONICAL_ORDER for name in _SHARED_TOOL_POLICY_ORDER)
    main_positions = [MIDDLEWARE_CANONICAL_ORDER.index(name) for name in _SHARED_TOOL_POLICY_ORDER]
    subagent_positions = [SUBAGENT_MIDDLEWARE_CANONICAL_ORDER.index(name) for name in _SHARED_TOOL_POLICY_ORDER]
    assert main_positions == sorted(main_positions)
    assert subagent_positions == sorted(subagent_positions)


def test_image_injection_is_outside_context_budget_middlewares():
    middleware = _assemble()
    names = [getattr(item, "name", "") for item in middleware]
    assert names.index("ImageInjectionMiddleware") < names.index("ContextCompressionMiddleware")
    assert names.index("ImageInjectionMiddleware") < names.index("ContextUsageMiddleware")


def test_shared_assembler_rejects_unregistered_or_missing_slots():
    with pytest.raises(ValueError, match="未登记"):
        assemble_middleware(("A",), {"B": object()})
    with pytest.raises(ValueError, match="缺槽位"):
        assemble_middleware(("A", "B"), {"A": object()})
