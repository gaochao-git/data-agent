"""全局枚举引用格式解析公共实现。"""

from __future__ import annotations


def split_enum_ref(enum_ref: str) -> tuple[str, str]:
    """拆分 enum_ref 为 (business_domain, enum_name)。

    格式：通用域 "enum_name"；业务域 "business_domain:enum_name"。
    enum_name 仅允许 [A-Za-z0-9_]，":" 分隔符无歧义；取最后一个冒号分段，
    未含冒号视为通用域。
    """
    text = str(enum_ref or "").strip()
    if ":" in text:
        domain, _, name = text.rpartition(":")
        return domain.strip(), name.strip()
    return "", text


__all__ = ["split_enum_ref"]
