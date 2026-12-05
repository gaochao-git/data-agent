"""系统管理的会话工作区目录常量。

``.system`` 是 workspace 下唯一的系统数据区：用户可见、可下载，但不可删改；
智能体只读。所有模块必须从这里获取路径，禁止自行拼字符串。
"""

from __future__ import annotations

from pathlib import PurePosixPath

SYSTEM_DIR_NAME = ".system"
WORKSPACE_VIRTUAL_ROOT = "/mnt/user-data/workspace"
SYSTEM_VIRTUAL_ROOT = f"{WORKSPACE_VIRTUAL_ROOT}/{SYSTEM_DIR_NAME}"
TOOL_RESULT_DIR_NAME = "tool-result"
TOOL_RESULT_VIRTUAL_ROOT = f"{SYSTEM_VIRTUAL_ROOT}/{TOOL_RESULT_DIR_NAME}"
_RESERVED_SYSTEM_DIR_NAMES = frozenset({TOOL_RESULT_DIR_NAME})


def validate_project_directory_name(project_name: str) -> str:
    """返回可安全用作 ``.system`` 子目录名的项目名。

    项目名直接展示给用户和智能体，因此保留中文等真实字符，不做转义；同时禁止
    路径分隔符、控制字符和系统保留目录名，确保它始终只是一个目录段。
    """
    name = str(project_name or "").strip()
    if not name:
        raise ValueError("项目名不能为空")
    if name in {".", ".."} or name.startswith("."):
        raise ValueError("项目名不能以点开头或使用 . / ..")
    if name in _RESERVED_SYSTEM_DIR_NAMES:
        raise ValueError(f"项目名不能使用系统保留目录名: {name}")
    if any(char in name for char in ("/", "\\", "\x00")):
        raise ValueError("项目名不能包含路径分隔符或空字节")
    if any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise ValueError("项目名不能包含控制字符")
    if len(name.encode("utf-8")) > 255:
        raise ValueError("项目名过长，无法作为目录名")
    return name


def project_virtual_root(project_name: str) -> str:
    """返回项目在智能体工作区中的真实虚拟根：``.system/<项目目录名>``。"""
    return f"{SYSTEM_VIRTUAL_ROOT}/{validate_project_directory_name(project_name)}"


def project_virtual_path(project_name: str, *parts: str) -> str:
    """返回项目虚拟根下的规范路径。"""
    return str(PurePosixPath(project_virtual_root(project_name)).joinpath(*parts))


def system_virtual_path(*parts: str) -> str:
    return str(PurePosixPath(SYSTEM_VIRTUAL_ROOT).joinpath(*parts))


__all__ = [
    "SYSTEM_DIR_NAME",
    "SYSTEM_VIRTUAL_ROOT",
    "TOOL_RESULT_DIR_NAME",
    "TOOL_RESULT_VIRTUAL_ROOT",
    "WORKSPACE_VIRTUAL_ROOT",
    "project_virtual_path",
    "project_virtual_root",
    "system_virtual_path",
    "validate_project_directory_name",
]
