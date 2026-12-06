"""ChatData 运行期配置适配器。"""

from __future__ import annotations

from typing import Any

from apps.chat_data_app.services import setting_service
from utils.runtime_settings import RuntimeSettingsPort


class ChatDataRuntimeSettings(RuntimeSettingsPort):
    async def get_runtime_setting(self, key: str, default: Any = None) -> Any:
        return await setting_service.get_runtime_setting(key, default)

    async def get_upload_size_limit(self) -> tuple[int, int]:
        return await setting_service.get_upload_size_limit()


__all__ = ["ChatDataRuntimeSettings"]
