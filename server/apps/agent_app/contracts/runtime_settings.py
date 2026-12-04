"""Agent 运行期配置读取端口。"""

from __future__ import annotations

from typing import Any, Protocol


class RuntimeSettingsPort(Protocol):
    """业务配置存储向 Agent 暴露的最小读取能力。"""

    async def get_runtime_setting(self, key: str, default: Any = None) -> Any: ...

    async def get_upload_size_limit(self) -> tuple[int, int]: ...


__all__ = ["RuntimeSettingsPort"]
