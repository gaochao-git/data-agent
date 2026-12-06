"""评测集用例与旧版 Markdown 的互转。

新代码以用例行为唯一数据来源；这里的 Markdown 只用于两件事：
- 存量数据迁移（parse）
- 保存时生成父表回滚快照（render），后续版本移除
"""

from __future__ import annotations

import re
from typing import Any

_CASE_HEADER_PATTERN = re.compile(r"^\s*case\s*(\d+)\s*[:：]\s*$", re.IGNORECASE)
_FIELD_PATTERN = re.compile(r"^\s*(问题|答案|备注)\s*[:：]\s*(.*)$")
_FIELD_KEYS = {"问题": "question_text", "答案": "expected_answer", "备注": "remark_text"}


def _new_case(case_no: str) -> dict[str, Any]:
    return {"case_no": case_no, "question_text": "", "expected_answer": "", "remark_text": ""}


def _parse_case_block(case_no: str, lines: list[str]) -> dict[str, Any] | None:
    case = _new_case(case_no)
    field: str | None = None
    for raw_line in lines:
        line = raw_line.rstrip()
        matched = _FIELD_PATTERN.match(line)
        if matched:
            field = _FIELD_KEYS[matched.group(1)]
            value = matched.group(2)
            case[field] = f"{case[field]}\n{value}".strip() if case[field] else value
            continue
        if field and line.strip():
            case[field] = f"{case[field]}\n{line}".strip()
    if not case["question_text"] and not case["expected_answer"]:
        return None
    return {key: str(value or "").strip() for key, value in case.items()}


def parse_case_markdown(markdown: str) -> list[dict[str, Any]]:
    """把旧版 Markdown 解析为用例列表；兼容中英文冒号、多行答案与 # 标题。"""
    lines = (markdown or "").splitlines()
    headers = [
        (index, f"case{int(matched.group(1))}")
        for index, line in enumerate(lines)
        if (matched := _CASE_HEADER_PATTERN.match(line))
    ]
    if not headers:
        case = _parse_case_block("case1", lines)
        return [case] if case else []
    cases: list[dict[str, Any]] = []
    for position, (start, case_no) in enumerate(headers):
        end = headers[position + 1][0] if position + 1 < len(headers) else len(lines)
        case = _parse_case_block(case_no, lines[start + 1 : end])
        if case:
            cases.append(case)
    return _dedupe_case_no(cases)


def _dedupe_case_no(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """重复编号补后缀，保证迁移后满足唯一键。"""
    seen: dict[str, int] = {}
    for item in cases:
        case_no = item["case_no"] or "case"
        count = seen.get(case_no, 0)
        seen[case_no] = count + 1
        if count:
            item["case_no"] = f"{case_no}-{count + 1}"
    return cases


def render_case_markdown(case_set_name: str, cases: list[dict[str, Any]]) -> str:
    """按旧版格式生成回滚快照，供旧代码读取。"""
    lines = [f"# {case_set_name}".strip()]
    for item in cases:
        lines.append("")
        lines.append(f"{item.get('case_no') or 'case'}:")
        lines.append(f"问题: {item.get('question_text') or ''}")
        lines.append(f"答案: {item.get('expected_answer') or ''}")
        remark = str(item.get("remark_text") or "").strip()
        if remark:
            lines.append(f"备注: {remark}")
    return "\n".join(lines).strip() + "\n"
