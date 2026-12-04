"""Input validation owned by the database query server."""

import re

SAFE_PATH_PATTERN = re.compile(r"^[a-zA-Z0-9_/.-]+$")


def validate_path(path: str) -> tuple[bool, str]:
    if not path:
        return False, "路径不能为空"
    if not SAFE_PATH_PATTERN.match(path):
        return False, "路径只允许字母、数字、下划线、斜杠、点、减号"
    return True, ""
