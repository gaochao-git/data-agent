"""会话工作区只读上下文与系统结果目录常量。

工作区 ``user-data`` 根下按用途具名平级组织：模型可写的 ``workspace`` / ``outputs`` /
``memory``，用户上传的 ``uploads``（只读），当前项目的固定挂载根 ``project``（只读），
以及工具外置结果目录 ``tool-results``（对模型只读、由后端专用通道写入）。

旧目录 ``workspace/.system/<项目名>`` 与 ``workspace/.system/tool-result`` 仅保留常量
供路径兼容与迁移脚本识别，新写入与新提示词一律使用本模块的新常量，禁止自行拼字符串。
"""

from __future__ import annotations

from pathlib import PurePosixPath

# 旧 .system 布局常量（仅历史路径字符串归一化、旧链接清理与迁移脚本使用，运行时不读取旧目录，禁止用于新写入路径）
SYSTEM_DIR_NAME = ".system"
WORKSPACE_VIRTUAL_ROOT = "/mnt/user-data/workspace"
SYSTEM_VIRTUAL_ROOT = f"{WORKSPACE_VIRTUAL_ROOT}/{SYSTEM_DIR_NAME}"
TOOL_RESULT_DIR_NAME = "tool-result"

# 新的一级平级只读根（逻辑 /mnt/user-data/<name> 与物理 user-data/<name> 一致）
PROJECT_DIR_NAME = "project"
PROJECT_VIRTUAL_ROOT = "/mnt/user-data/project"
TOOL_RESULTS_DIR_NAME = "tool-results"
TOOL_RESULTS_VIRTUAL_ROOT = f"/mnt/user-data/{TOOL_RESULTS_DIR_NAME}"
# 工具外置结果的规范虚拟根统一指向新一级目录，供记录对象直接生成新 result_path。
TOOL_RESULT_VIRTUAL_ROOT = TOOL_RESULTS_VIRTUAL_ROOT

_RESERVED_SYSTEM_DIR_NAMES = frozenset({TOOL_RESULT_DIR_NAME})


def validate_project_directory_name(project_name: str) -> str:
    """校验项目目录名（作为展示名与历史映射记录，须为安全单段目录名）。

    项目名直接展示给用户和智能体，因此保留中文等真实字符，不做转义；同时禁止
    路径分隔符、冒号、控制字符和系统保留目录名，确保它始终只是一个目录段。
    """
    name = str(project_name or "").strip()
    if not name:
        raise ValueError("项目名不能为空")
    if name in {".", ".."} or name.startswith("."):
        raise ValueError("项目名不能以点开头或使用 . / ..")
    if name in _RESERVED_SYSTEM_DIR_NAMES:
        raise ValueError(f"项目名不能使用系统保留目录名: {name}")
    if ":" in name:
        raise ValueError("项目名不能包含冒号")
    if any(char in name for char in ("/", "\\", "\x00")):
        raise ValueError("项目名不能包含路径分隔符或空字节")
    if any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise ValueError("项目名不能包含控制字符")
    if len(name.encode("utf-8")) > 255:
        raise ValueError("项目名过长，无法作为目录名")
    return name


def sanitize_project_directory_name(project_name: str) -> str:
    """把来源展示名规范为可用的项目目录名（仅用于来源派生目录，不改展示名）。

    项目目录名同时作为宿主物理目录与沙箱挂载路径，须替换 Docker 不支持的冒号；
    替换后再走统一校验，非法字符（路径分隔符、控制字符等）仍直接拒绝。
    """
    return validate_project_directory_name(str(project_name or "").strip().replace(":", "_"))


def project_virtual_root(project_name: str | None = None) -> str:
    """返回当前项目在智能体工作区中的固定虚拟根 ``/mnt/user-data/project``。

    保留可选参数仅为兼容旧调用签名（参数不再参与路径拼接）。
    """
    return PROJECT_VIRTUAL_ROOT


def project_virtual_path(project_name: str | None = None, *parts: str) -> str:
    """返回项目固定虚拟根下的规范路径（第一个参数为兼容保留，不参与路径拼接）。"""
    return str(PurePosixPath(PROJECT_VIRTUAL_ROOT).joinpath(*parts))


def system_virtual_path(*parts: str) -> str:
    """旧 ``.system`` 虚拟路径（仅旧数据兼容排查使用）。"""
    return str(PurePosixPath(SYSTEM_VIRTUAL_ROOT).joinpath(*parts))


__all__ = [
    "PROJECT_DIR_NAME",
    "PROJECT_VIRTUAL_ROOT",
    "SYSTEM_DIR_NAME",
    "SYSTEM_VIRTUAL_ROOT",
    "TOOL_RESULTS_DIR_NAME",
    "TOOL_RESULTS_VIRTUAL_ROOT",
    "TOOL_RESULT_DIR_NAME",
    "TOOL_RESULT_VIRTUAL_ROOT",
    "WORKSPACE_VIRTUAL_ROOT",
    "project_virtual_path",
    "project_virtual_root",
    "sanitize_project_directory_name",
    "system_virtual_path",
    "validate_project_directory_name",
]
