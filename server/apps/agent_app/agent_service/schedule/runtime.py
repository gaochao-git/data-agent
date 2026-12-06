"""定时任务调度 Runtime 的进程级装配入口。

调度实现留在本包；进程级单例由组合根初始化，业务 Agent 标识只在装配时注入。
"""

from __future__ import annotations

from .agent_schedule_runtime import AgentScheduleRuntime

_runtime: AgentScheduleRuntime | None = None


def init_agent_schedule_runtime(agent_id: str) -> AgentScheduleRuntime:
    """由组合根注入 Agent 标识并初始化进程级单例。"""
    global _runtime
    _runtime = AgentScheduleRuntime(agent_id=agent_id)
    return _runtime


def get_agent_schedule_runtime() -> AgentScheduleRuntime:
    """获取已装配的调度 Runtime。"""
    if _runtime is None:
        raise RuntimeError("定时任务调度 Runtime 尚未装配")
    return _runtime


__all__ = ["AgentScheduleRuntime", "get_agent_schedule_runtime", "init_agent_schedule_runtime"]
