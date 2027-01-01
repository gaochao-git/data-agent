"""Shared logical path and permission policy for conversation workspaces."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal, cast
from urllib.parse import unquote

from utils.skill_paths import SKILLS_VIRTUAL_ROOT
from utils.workspace_system_paths import (
    PROJECT_DIR_NAME,
    SYSTEM_DIR_NAME,
    TOOL_RESULT_DIR_NAME,
    TOOL_RESULTS_DIR_NAME,
)

WorkspacePathKind = Literal["workspace", "outputs", "uploads", "memory", "skills", "project", "tool-results"]

# 工作区规范虚拟前缀（模型/前端唯一合法形式），与沙箱挂载路径字面一致。
USER_DATA_VIRTUAL_ROOT = "/mnt/user-data"

_WORKSPACE_ROOTS = frozenset({"workspace", "outputs", "uploads", "memory", "project", "tool-results"})
_WRITABLE_KINDS = frozenset({"workspace", "outputs", "memory"})
_READONLY_KIND_LABELS = "uploads/、project/、tool-results/ 为只读目录"


@dataclass(frozen=True)
class LogicalWorkspacePath:
    """A validated logical path before backend-specific path translation."""

    normalized: str
    kind: WorkspacePathKind
    relative_path: str

    @property
    def is_tool_result(self) -> bool:
        return self.kind == "tool-results"

    @property
    def is_project(self) -> bool:
        return self.kind == "project"

    @property
    def is_system_root(self) -> bool:
        """是否为只读系统目录（project、tool-results，以及旧 .system 残留路径段）。"""
        if self.kind == "workspace":
            return self.relative_path == SYSTEM_DIR_NAME or self.relative_path.startswith(f"{SYSTEM_DIR_NAME}/")
        return self.kind in {"project", "tool-results"}

    @property
    def is_system_result(self) -> bool:
        """系统管理的工具结果目录：/mnt/user-data/tool-results。"""
        return self.is_tool_result

    @property
    def is_skill(self) -> bool:
        return self.kind == "skills"


class WorkspacePathPolicy:
    """Validate logical workspace paths independently from storage backends."""

    def parse(self, path: str, *, allow_empty: bool = False) -> LogicalWorkspacePath:
        """严进：只接受规范形式 /mnt/user-data/<root>/... 与只读技能 /mnt/skills/<name>/...。

        裸别名（/workspace/...）、相对形式（workspace/...）、./ 前缀一律拒绝，
        报错信息携带规范形式要求，保证模型可自我纠正。
        """
        raw = unquote(str(path or "").strip())
        if not raw:
            if allow_empty:
                return LogicalWorkspacePath("", "workspace", "")
            raise ValueError("路径必须以 /mnt/user-data/ 或 /mnt/skills/ 开头")
        if "\x00" in raw:
            raise ValueError("路径不能包含空字节")
        if raw == SKILLS_VIRTUAL_ROOT:
            raise ValueError("技能路径必须包含技能名")
        if raw.startswith(f"{SKILLS_VIRTUAL_ROOT}/"):
            if "\\" in raw:
                # Windows 风格分隔符在 Linux 下是文件名字符，但在本地模式
                # （开发机可能为 Windows）会变成目录穿越；统一在入口拒绝。
                raise ValueError("路径不能包含反斜杠分隔符")
            self._assert_canonical(raw, path)
            return self._build_skill_path(raw[len(SKILLS_VIRTUAL_ROOT) + 1 :], raw)

        prefix = f"{USER_DATA_VIRTUAL_ROOT}/"
        if not raw.startswith(prefix):
            raise ValueError(f"路径必须以 /mnt/user-data/ 或 /mnt/skills/ 开头: {path}")
        if "\\" in raw:
            raise ValueError("路径不能包含反斜杠分隔符")
        self._assert_canonical(raw, path)
        kind, sub_parts = _parse_user_data_root_parts(raw, path)
        relative = "/".join(sub_parts)
        normalized = kind if not relative else f"{kind}/{relative}"
        return LogicalWorkspacePath(
            normalized,
            cast(WorkspacePathKind, kind),
            relative,
        )

    def assert_readable(self, logical_path: LogicalWorkspacePath) -> None:
        if logical_path.is_skill and not logical_path.relative_path:
            raise ValueError("技能路径必须包含技能名")

    def assert_writable(
        self,
        logical_path: LogicalWorkspacePath,
        *,
        allow_uploads_write: bool = False,
    ) -> None:
        """校验逻辑路径可写。

        ``allow_uploads_write`` 只服务于**人侧**的 uploads 删除接口（用户清理自己上传的文件），
        默认为 False：uploads 在沙箱内是只读挂载，智能体的 file_write/file_edit 不应拿到写权限。
        绝不要用「把 uploads 加进白名单」的方式实现，否则等于顺带把写权限也给了模型工具。
        """
        if logical_path.kind not in _WRITABLE_KINDS and not (allow_uploads_write and logical_path.kind == "uploads"):
            raise ValueError(f"只允许写入 workspace/、outputs/ 或 memory/（{_READONLY_KIND_LABELS}）")
        if logical_path.is_system_root:
            raise ValueError(f"不允许修改系统只读目录（{_READONLY_KIND_LABELS}）")

    def to_sandbox_path(self, logical_path: LogicalWorkspacePath) -> str:
        if logical_path.is_skill:
            return f"{SKILLS_VIRTUAL_ROOT}/{logical_path.relative_path}"
        return f"{USER_DATA_VIRTUAL_ROOT}/{logical_path.normalized}"

    @staticmethod
    def _assert_canonical(raw: str, original: str) -> None:
        """拒绝重复斜杠、尾斜杠和 "." 段，保证“规范形式”契约可验证。"""
        if raw.endswith("/"):
            raise ValueError(f"路径不能以斜杠结尾: {original}")
        if "//" in raw:
            raise ValueError(f"路径不能包含连续斜杠: {original}")
        if any(segment == "." for segment in raw.split("/")):
            raise ValueError(f"路径不能包含 '.' 段: {original}")

    @staticmethod
    def _build_skill_path(relative: str, original: str) -> LogicalWorkspacePath:
        parts = PurePosixPath(relative).parts
        if not parts or parts[0] in {"", ".", ".."} or ".." in parts:
            raise ValueError(f"技能路径无效: {original}")
        skill_relative = "/".join(parts)
        return LogicalWorkspacePath(
            f"{SKILLS_VIRTUAL_ROOT}/{skill_relative}",
            "skills",
            skill_relative,
        )


def _parse_user_data_root_parts(raw: str, original: str) -> tuple[str, tuple[str, ...]]:
    prefix = f"{USER_DATA_VIRTUAL_ROOT}/"
    parts = PurePosixPath(raw[len(prefix) :]).parts
    if not parts or ".." in parts:
        raise ValueError(f"路径越界，禁止访问当前会话目录之外的路径: {original}")
    kind = parts[0]
    if kind not in _WORKSPACE_ROOTS:
        raise ValueError(
            "只允许访问 /mnt/user-data/workspace、/mnt/user-data/outputs、"
            "/mnt/user-data/uploads、/mnt/user-data/memory、"
            "/mnt/user-data/project 或 /mnt/user-data/tool-results"
        )
    sub_parts = parts[1:]
    if kind == "workspace" and sub_parts and sub_parts[0] == SYSTEM_DIR_NAME:
        return _normalize_legacy_system_parts(sub_parts)
    return kind, sub_parts


def _normalize_legacy_system_parts(sub_parts: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    """把已通过 ``..`` 安全校验的旧 ``.system/...`` 子段归一化为新的一级只读根。

    - ``.system/tool-result/<file>`` → ``("tool-results", ("<file>",))``；
    - ``.system/<项目名>/<rel>`` → ``("project", ("<rel>",))``（剥掉旧路径里的项目名段）；
    - 仅 ``.system`` 本身或 ``.system/.project`` 等历史内部目录原样保留，由 ``is_system_root`` 按只读系统目录拒绝写入/删除。
    """
    if len(sub_parts) < 2:
        return "workspace", sub_parts
    target_name = sub_parts[1]
    if target_name == TOOL_RESULT_DIR_NAME:
        return TOOL_RESULTS_DIR_NAME, sub_parts[2:]
    if not target_name.startswith("."):
        return PROJECT_DIR_NAME, sub_parts[2:]
    return "workspace", sub_parts


WORKSPACE_PATH_POLICY = WorkspacePathPolicy()

__all__ = [
    "LogicalWorkspacePath",
    "USER_DATA_VIRTUAL_ROOT",
    "WORKSPACE_PATH_POLICY",
    "WorkspacePathKind",
    "WorkspacePathPolicy",
]
