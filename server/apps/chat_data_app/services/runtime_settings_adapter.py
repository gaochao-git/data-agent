"""ChatData 运行期配置适配器。"""

from __future__ import annotations

from typing import Any

from apps.agent_app.contracts.runtime_settings import RuntimeSettingsPort

from . import setting_service


class ChatDataRuntimeSettings(RuntimeSettingsPort):
    async def get_runtime_setting(self, key: str, default: Any = None) -> Any:
        return await setting_service.get_runtime_setting(key, default)

    async def get_upload_size_limit(self) -> tuple[int, int]:
        return await setting_service.get_upload_size_limit()


__all__ = ["ChatDataRuntimeSettings"]
