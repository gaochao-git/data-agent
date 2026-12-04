"""Output truncation and diagnostic logging for the database query server."""

from datetime import datetime
from pathlib import Path

from .config import CHAT_DATA_HOME


def _log_dir() -> Path:
    log_path = Path(CHAT_DATA_HOME) / "logs" / "mcp_servers" / "db_query_server"
    log_path.mkdir(parents=True, exist_ok=True)
    return log_path


def debug_log(msg: str) -> None:
    """Append a diagnostic log entry."""
    log_file = _log_dir() / f"{datetime.now().strftime('%Y-%m-%d')}.log"
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {msg}\n")


def truncate_output(
    output: str,
    max_size_kb: int = 25,
    max_lines: int | None = None,
    preserve_header: bool = False,
) -> dict:
    """Truncate oversized tool output while preserving response metadata."""
    max_size_bytes = max_size_kb * 1024

    lines = output.strip().split("\n") if output.strip() else []
    total_lines = len(lines)

    if total_lines == 0:
        return {
            "content": "",
            "truncated": False,
            "metadata": {
                "total_lines": 0,
                "returned_lines": 0,
                "output_size_kb": 0.0,
                "truncated_by": None,
            },
            "warning": None,
        }

    header = None
    content_lines = lines

    if preserve_header and lines:
        header = lines[0]
        content_lines = lines[1:]

    truncated_by_lines = False
    if max_lines is not None and len(content_lines) > max_lines:
        content_lines = content_lines[:max_lines]
        truncated_by_lines = True

    assembled_output = header + "\n" + "\n".join(content_lines) if header else "\n".join(content_lines)

    truncated_by_size = False
    output_bytes = len(assembled_output.encode("utf-8"))

    if output_bytes > max_size_bytes:
        truncated_by_size = True
        byte_budget = max_size_bytes
        truncated_lines = []

        if header:
            header_bytes = len(header.encode("utf-8")) + 1
            byte_budget -= header_bytes
            truncated_lines.append(header)

        for line in content_lines:
            line_bytes = len(line.encode("utf-8")) + 1
            if byte_budget - line_bytes < 0:
                break
            truncated_lines.append(line)
            byte_budget -= line_bytes

        assembled_output = "\n".join(truncated_lines)
        actual_lines = len(truncated_lines) - (1 if header else 0)
    else:
        actual_lines = len(content_lines)

    truncated = truncated_by_lines or truncated_by_size
    if truncated_by_lines and truncated_by_size:
        truncated_by = "both"
    elif truncated_by_lines:
        truncated_by = "lines"
    elif truncated_by_size:
        truncated_by = "size"
    else:
        truncated_by = None

    warning = None
    if truncated:
        reasons = []
        if truncated_by_lines:
            reasons.append(f"行数超过 {max_lines} 限制")
        if truncated_by_size:
            reasons.append(f"大小超过 {max_size_kb}KB 限制")

        content_total = total_lines - (1 if header else 0)
        warning = (
            f"输出已截断（{', '.join(reasons)}）| "
            f"原始 {content_total} 行，返回 {actual_lines} 行 | "
            f"建议使用更精确的过滤条件"
        )

    return {
        "content": assembled_output,
        "truncated": truncated,
        "metadata": {
            "total_lines": total_lines - (1 if header else 0),
            "returned_lines": actual_lines,
            "output_size_kb": round(len(assembled_output.encode("utf-8")) / 1024, 2),
            "truncated_by": truncated_by,
        },
        "warning": warning,
    }
