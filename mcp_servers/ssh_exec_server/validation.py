"""Input validation owned by the SSH execution server."""

import re

SAFE_PATH_PATTERN = re.compile(r"^[a-zA-Z0-9_/.-]+$")
SAFE_FILTER_PATTERN = re.compile(r"^[a-zA-Z0-9_.-]+$")


def validate_path(path: str) -> tuple[bool, str]:
    if not path:
        return False, "路径不能为空"
    if not SAFE_PATH_PATTERN.match(path):
        return False, "路径只允许字母、数字、下划线、斜杠、点、减号"
    return True, ""


def validate_filter(filter_str: str) -> tuple[bool, str]:
    if not filter_str:
        return True, ""
    if not SAFE_FILTER_PATTERN.match(filter_str):
        return False, "过滤词只允许字母、数字、下划线、点、减号"
    return True, ""


def validate_host(host: str) -> tuple[bool, str]:
    if not host:
        return False, "主机地址不能为空"
    if not SAFE_FILTER_PATTERN.match(host):
        return False, "主机地址只允许字母、数字、下划线、点、减号"
    return True, ""
