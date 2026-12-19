"""按文件类型选择确定性的知识源抽取器。

这些 adapter 负责结构化事实的抽取（SQL schema、代码 AST、表格画像），
LLM Wiki 编译只负责归纳成文；不能把结构解析也交给模型猜。
"""

from __future__ import annotations

import csv
import importlib
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

CSV_PROFILE_ROWS = 20000
CSV_SAMPLE_VALUES = 3
CSV_HEAD_ROWS = 5
MAX_AST_DEFINITIONS = 120
MAX_AST_IMPORTS = 40
MAX_AST_CALLS = 20
SQL_DIALECTS = ("mysql", "postgres", "tsql", "sqlite", "oracle")


@dataclass
class AdapterResult:
    """一个文件经专用 adapter 抽取后的结果。"""

    adapter: str
    kind: str
    text: str
    structured: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    can_verify_quotes: bool = True


CODE_GRAMMAR_SPECS: dict[str, tuple[str, str, str]] = {
    ".py": ("python", "tree_sitter_python", "language"),
    ".pyi": ("python", "tree_sitter_python", "language"),
    ".js": ("javascript", "tree_sitter_javascript", "language"),
    ".jsx": ("javascript", "tree_sitter_javascript", "language"),
    ".ts": ("typescript", "tree_sitter_typescript", "language_typescript"),
    ".tsx": ("tsx", "tree_sitter_typescript", "language_tsx"),
    ".go": ("go", "tree_sitter_go", "language"),
    ".java": ("java", "tree_sitter_java", "language"),
    ".kt": ("kotlin", "tree_sitter_kotlin", "language"),
    ".rs": ("rust", "tree_sitter_rust", "language"),
    ".c": ("c", "tree_sitter_c", "language"),
    ".h": ("c", "tree_sitter_c", "language"),
    ".cc": ("cpp", "tree_sitter_cpp", "language"),
    ".cpp": ("cpp", "tree_sitter_cpp", "language"),
    ".hpp": ("cpp", "tree_sitter_cpp", "language"),
    ".cs": ("csharp", "tree_sitter_c_sharp", "language"),
    ".rb": ("ruby", "tree_sitter_ruby", "language"),
    ".php": ("php", "tree_sitter_php", "language_php"),
    ".swift": ("swift", "tree_sitter_swift", "language"),
    ".scala": ("scala", "tree_sitter_scala", "language"),
    ".sh": ("bash", "tree_sitter_bash", "language"),
    ".bash": ("bash", "tree_sitter_bash", "language"),
    ".ps1": ("powershell", "tree_sitter_powershell", "language"),
    ".lua": ("lua", "tree_sitter_lua", "language"),
}

DEFINITION_NODE_TYPES = frozenset(
    {
        "function_definition",
        "function_declaration",
        "function_item",
        "function_statement",
        "generator_function_declaration",
        "method_definition",
        "method_declaration",
        "method",
        "singleton_method",
        "class_definition",
        "class_declaration",
        "class_specifier",
        "class",
        "struct_specifier",
        "struct_item",
        "struct_declaration",
        "struct",
        "enum_specifier",
        "enum_item",
        "enum_declaration",
        "interface_declaration",
        "trait_item",
        "trait_declaration",
        "trait_definition",
        "protocol_declaration",
        "extension_declaration",
        "impl_item",
        "namespace_definition",
        "type_alias_declaration",
        "type_definition",
        "type_item",
        "object_definition",
        "object_declaration",
        "constructor_declaration",
        "record_declaration",
        "init_declaration",
        "module",
        "mod_item",
    }
)

CALL_NODE_TYPES = frozenset(
    {
        "call",
        "call_expression",
        "method_invocation",
        "function_call_expression",
        "scoped_call_expression",
        "member_call_expression",
        "invocation_expression",
    }
)


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _sql_id(node: Any) -> str:
    return str(getattr(node, "name", "") or "").strip()


def _sql_type(node: Any, dialect: str) -> str:
    if node is None:
        return ""
    return str(node.sql(dialect=dialect)).strip()


def _sql_comment(constraint: exp.ColumnConstraint) -> str:
    kind = getattr(constraint, "kind", None)
    value = getattr(kind, "this", None)
    if isinstance(value, exp.Literal):
        return str(value.this or "").strip()
    return str(value or "").strip()


def _sql_column(column: exp.ColumnDef, dialect: str) -> dict[str, Any]:
    item: dict[str, Any] = {
        "name": _sql_id(column.this),
        "type": _sql_type(column.args.get("kind"), dialect),
        "primary_key": False,
        "nullable": True,
        "comment": "",
        "default": "",
        "unique": False,
    }
    constraints = column.args.get("constraints") or []
    for constraint in constraints:
        kind = getattr(constraint, "kind", None)
        if isinstance(kind, exp.PrimaryKeyColumnConstraint):
            item["primary_key"] = True
        elif isinstance(kind, exp.NotNullColumnConstraint):
            item["nullable"] = bool(kind.args.get("allow_null"))
        elif isinstance(kind, exp.UniqueColumnConstraint):
            item["unique"] = True
        elif isinstance(kind, exp.CommentColumnConstraint):
            item["comment"] = _sql_comment(constraint)
        elif isinstance(kind, exp.DefaultColumnConstraint):
            item["default"] = _sql_type(kind.this, dialect)
    if item["primary_key"]:
        item["nullable"] = False
    return item


def _sql_column_names(nodes: Any) -> list[str]:
    if not isinstance(nodes, list):
        return []
    return [name for node in nodes if (name := _sql_id(node))]


def _sql_reference(reference: Any) -> tuple[str, list[str]]:
    if not isinstance(reference, exp.Reference):
        return "", []
    target = reference.args.get("this")
    if isinstance(target, exp.Schema):
        table = _sql_id(target.this)
        columns = _sql_column_names(target.expressions)
        return table, columns
    return _sql_id(target), _sql_column_names(reference.expressions)


def _sql_foreign_key(fk: exp.ForeignKey, constraint: Any, dialect: str) -> dict[str, Any]:
    target_table, target_columns = _sql_reference(fk.args.get("reference"))
    return {
        "name": _sql_id(getattr(constraint, "this", None)) or "",
        "columns": _sql_column_names(fk.expressions),
        "ref_table": target_table,
        "ref_columns": target_columns,
        "sql": str(fk.sql(dialect=dialect)),
    }


def _sql_foreign_keys(expressions: list[Any], dialect: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in expressions:
        if isinstance(item, exp.Constraint):
            for child in item.expressions:
                if isinstance(child, exp.ForeignKey):
                    result.append(_sql_foreign_key(child, item, dialect))
        elif isinstance(item, exp.ForeignKey):
            result.append(_sql_foreign_key(item, None, dialect))
    return result


def _sql_primary_keys(expressions: list[Any], columns: list[dict[str, Any]]) -> None:
    for item in expressions:
        if isinstance(item, exp.PrimaryKey):
            for name in _sql_column_names(item.expressions):
                for column in columns:
                    if column["name"] == name:
                        column["primary_key"] = True
                        column["nullable"] = False


def _sql_table(create: exp.Create, dialect: str) -> dict[str, Any] | None:
    schema = create.this
    if not isinstance(schema, exp.Schema):
        return None
    table_name = str(getattr(schema.this, "name", "") or "").strip()
    if not table_name:
        return None
    expressions = list(schema.expressions)
    columns = [_sql_column(item, dialect) for item in expressions if isinstance(item, exp.ColumnDef)]
    _sql_primary_keys(expressions, columns)
    primary_key = [column["name"] for column in columns if column["primary_key"]]
    return {
        "name": table_name,
        "columns": columns,
        "primary_key": primary_key,
        "foreign_keys": _sql_foreign_keys(expressions, dialect),
    }


def _alter_foreign_keys(statements: list[Any], dialect: str, tables: list[dict[str, Any]]) -> None:
    by_name = {table["name"]: table for table in tables}
    for statement in statements:
        if not isinstance(statement, exp.Alter):
            continue
        table = by_name.get(_sql_id(statement.this))
        if table is None:
            continue
        for action in statement.args.get("actions") or []:
            for expression in getattr(action, "expressions", []) or []:
                for child in getattr(expression, "expressions", []) or []:
                    if isinstance(child, exp.ForeignKey):
                        table["foreign_keys"].append(_sql_foreign_key(child, expression, dialect))
                if isinstance(expression, exp.ForeignKey):
                    table["foreign_keys"].append(_sql_foreign_key(expression, None, dialect))


def parse_sql_schema(sql: str) -> tuple[str, list[dict[str, Any]]]:
    """用 sqlglot 将 CREATE TABLE DDL 解析成确定性的表结构。"""
    best: tuple[str, list[dict[str, Any]]] | None = None
    for dialect in SQL_DIALECTS:
        try:
            statements = sqlglot.parse(sql, read=dialect)
        except Exception:
            continue
        tables = [
            table
            for statement in statements
            if isinstance(statement, exp.Create) and (table := _sql_table(statement, dialect)) is not None
        ]
        if tables:
            _alter_foreign_keys(statements, dialect, tables)
        if best is None or len(tables) > len(best[1]):
            best = (dialect, tables)
        if tables:
            break
    if not best or not best[1]:
        raise ValueError("未识别出 CREATE TABLE 表结构")
    return best


def _md_escape(value: Any) -> str:
    return str(value or "").replace("|", "\\|").replace("\n", " ").strip()


def sql_schema_markdown(dialect: str, tables: list[dict[str, Any]]) -> str:
    lines = [
        "## SQL DDL 结构抽取（sqlglot）",
        f"- 方言：{dialect}",
        f"- 表数量：{len(tables)}",
        f"- 外键数量：{sum(len(table['foreign_keys']) for table in tables)}",
    ]
    for table in tables:
        lines.append("")
        lines.append(f"### {table['name']}")
        lines.append(f"- 主键：{', '.join(table['primary_key']) or '无'}")
        lines.append("| 列名 | 类型 | 主键 | 可空 | 默认 | 注释 |")
        lines.append("|---|---|---|---|---|---|")
        for column in table["columns"]:
            lines.append(
                "| {name} | {type} | {pk} | {nullable} | {default} | {comment} |".format(
                    name=_md_escape(column["name"]),
                    type=_md_escape(column["type"]),
                    pk="是" if column["primary_key"] else "",
                    nullable="是" if column["nullable"] else "否",
                    default=_md_escape(column["default"]),
                    comment=_md_escape(column["comment"]),
                )
            )
        for fk in table["foreign_keys"]:
            source_columns = ", ".join(fk["columns"])
            target_columns = ", ".join(fk["ref_columns"])
            lines.append(f"- 外键 `{fk['name'] or '未命名'}`：({source_columns}) → {fk['ref_table']}({target_columns})")
    return "\n".join(lines).strip()


def _sql_adapter(path: Path) -> AdapterResult:
    source = _decode_text(path.read_bytes())
    dialect, tables = parse_sql_schema(source)
    structured = {
        "dialect": dialect,
        "tables": tables,
        "foreign_keys": [
            {"source_table": table["name"], **foreign_key} for table in tables for foreign_key in table["foreign_keys"]
        ],
    }
    summary = sql_schema_markdown(dialect, tables)
    return AdapterResult(
        adapter="sqlglot",
        kind="sql_schema",
        text=f"{summary}\n\n## 原始 DDL\n\n```sql\n{source}\n```",
        structured=structured,
    )


def _tree_sitter_language(suffix: str) -> tuple[str, Any] | None:
    spec = CODE_GRAMMAR_SPECS.get(suffix)
    if spec is None:
        return None
    language_name, module_name, function_name = spec
    try:
        module = importlib.import_module(module_name)
        from tree_sitter import Language

        return language_name, Language(getattr(module, function_name)())
    except Exception:
        return None


def _walk_nodes(node: Any):
    yield node
    for child in getattr(node, "named_children", []):
        yield from _walk_nodes(child)


def _node_line(node: Any) -> int:
    return int(node.start_point[0]) + 1


def _node_text(node: Any, limit: int = 120) -> str:
    text = node.text.decode("utf-8", errors="replace").strip() if node is not None else ""
    return " ".join(text.split())[:limit]


def _definition_name(node: Any) -> str:
    for field_name in ("name", "declarator"):
        child = node.child_by_field_name(field_name)
        if child is not None:
            text = _node_text(child, 100)
            if text:
                return text
    return _node_text(node, 100)


def _code_imports(root: Any) -> list[dict[str, Any]]:
    imports: list[dict[str, Any]] = []
    for node in _walk_nodes(root):
        node_type = str(node.type)
        is_import = "import" in node_type or node_type in {"use_declaration", "preproc_include", "include_statement"}
        if is_import:
            imports.append({"line": _node_line(node), "text": _node_text(node, 200)})
        if len(imports) >= MAX_AST_IMPORTS:
            break
    return imports


def _code_definitions(root: Any) -> list[dict[str, Any]]:
    definitions: list[dict[str, Any]] = []
    for node in _walk_nodes(root):
        if node.type in DEFINITION_NODE_TYPES:
            definitions.append({"type": str(node.type), "name": _definition_name(node), "line": _node_line(node)})
        if len(definitions) >= MAX_AST_DEFINITIONS:
            break
    return definitions


def _code_calls(root: Any) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for node in _walk_nodes(root):
        if node.type not in CALL_NODE_TYPES:
            continue
        callee = (
            node.child_by_field_name("function")
            or node.child_by_field_name("name")
            or node.child_by_field_name("method")
        )
        name = _node_text(callee, 80)
        if name:
            counts[name] = counts.get(name, 0) + 1
    return [
        {"name": name, "count": count}
        for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:MAX_AST_CALLS]
    ]


def _code_adapter(path: Path) -> AdapterResult | None:
    suffix = path.suffix.lower()
    parsed = _tree_sitter_language(suffix)
    if parsed is None:
        return None
    language_name, language = parsed
    from tree_sitter import Parser

    source = path.read_bytes()
    tree = Parser(language).parse(source)
    root = tree.root_node
    definitions = _code_definitions(root)
    imports = _code_imports(root)
    calls = _code_calls(root)
    notes: list[str] = []
    if root.has_error:
        notes.append("tree-sitter AST 解析存在语法错误，结构摘要可能不完整")
    lines = [
        "## 代码结构抽取（tree-sitter AST）",
        f"- 语言：{language_name}",
        f"- 代码行数：{source.count(b'\\n') + 1}",
        f"- 解析状态：{'有语法错误' if root.has_error else '正常'}",
        "",
        f"### 定义（{len(definitions)}）",
    ]
    lines.extend(f"- {item['type']} `{item['name']}`（第 {item['line']} 行）" for item in definitions)
    lines.extend(["", f"### 导入（{len(imports)}）"])
    lines.extend(f"- 第 {item['line']} 行：`{item['text']}`" for item in imports)
    lines.extend(["", f"### 调用频率 Top {len(calls)}"])
    lines.extend(f"- `{item['name']}` × {item['count']}" for item in calls)
    summary = "\n".join(lines)
    structured = {
        "language": language_name,
        "has_parse_error": bool(root.has_error),
        "definitions": definitions,
        "imports": imports,
        "calls": calls,
    }
    return AdapterResult(
        adapter="tree-sitter",
        kind="code_ast",
        text=f"{summary}\n\n## 源码\n\n```{language_name}\n{_decode_text(source)}\n```",
        structured=structured,
        notes=notes,
    )


def _infer_value_type(values: list[str]) -> str:
    cleaned = [value.strip() for value in values if value.strip()]
    if not cleaned:
        return "unknown"
    if all(re.fullmatch(r"[+-]?\d+", value) for value in cleaned):
        return "integer"
    number_pattern = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
    if all(re.fullmatch(number_pattern, value) for value in cleaned):
        return "number"
    if all(re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[ T].*)?", value) for value in cleaned):
        return "datetime"
    return "string"


def _profile_columns(headers: list[str], rows: list[list[str]]) -> list[dict[str, Any]]:
    width = max(len(headers), *(len(row) for row in rows), 0)
    normalized_headers = [
        headers[index].strip() if index < len(headers) and headers[index].strip() else f"列{index + 1}"
        for index in range(width)
    ]
    total = len(rows)
    profiles: list[dict[str, Any]] = []
    for index, name in enumerate(normalized_headers):
        values = [row[index].strip() for row in rows if index < len(row)]
        non_empty = [value for value in values if value]
        distinct = list(dict.fromkeys(non_empty))[:CSV_SAMPLE_VALUES]
        profiles.append(
            {
                "name": name,
                "inferred_type": _infer_value_type(non_empty[:500]),
                "null_rate": round((total - len(non_empty)) / total, 3) if total else 0,
                "samples": distinct,
            }
        )
    return profiles


def _table_markdown(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = [
        "| " + " | ".join(_md_escape(item) for item in headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    lines.extend("| " + " | ".join(_md_escape(item) for item in row) + " |" for row in rows)
    return lines


def _profile_markdown(title: str, profiles: list[dict[str, Any]], rows: list[list[str]], notes: list[str]) -> str:
    lines = [f"## {title}", f"- 列数：{len(profiles)}", f"- 采样数据行：{len(rows)}"]
    lines.append("| 列名 | 推断类型 | 空值率 | 样例 |")
    lines.append("|---|---|---|---|")
    lines.extend(
        "| {name} | {type} | {null_rate} | {samples} |".format(
            name=_md_escape(item["name"]),
            type=_md_escape(item["inferred_type"]),
            null_rate=item["null_rate"],
            samples=_md_escape(", ".join(item["samples"])),
        )
        for item in profiles
    )
    lines.extend(notes)
    return "\n".join(lines)


def _csv_adapter(path: Path) -> AdapterResult:
    source = _decode_text(path.read_bytes())
    reader = csv.reader(io.StringIO(source))
    rows = list(reader)
    if not rows:
        raise ValueError("CSV 为空")
    headers = rows[0]
    data_rows = rows[1 : CSV_PROFILE_ROWS + 1]
    profiles = _profile_columns(headers, data_rows)
    notes: list[str] = []
    if len(rows) - 1 > CSV_PROFILE_ROWS:
        notes.append(f"- CSV 已截断：仅分析前 {CSV_PROFILE_ROWS} 数据行")
    markdown = _profile_markdown("CSV 数据画像", profiles, data_rows[:CSV_HEAD_ROWS], notes)
    markdown += "\n\n### 前 5 行数据\n\n" + "\n".join(_table_markdown(headers, data_rows[:CSV_HEAD_ROWS]))
    structured = {
        "row_count": len(data_rows),
        "columns": profiles,
        "sample_rows": data_rows[:CSV_HEAD_ROWS],
        "truncated": len(rows) - 1 > CSV_PROFILE_ROWS,
    }
    return AdapterResult(
        adapter="csv-profile", kind="tabular_profile", text=markdown, structured=structured, notes=notes
    )


def _excel_adapter(path: Path) -> AdapterResult:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    sheets: list[dict[str, Any]] = []
    lines: list[str] = ["## XLSX 表格画像（openpyxl）"]
    notes: list[str] = []
    try:
        for sheet in workbook.worksheets:
            raw_rows = []
            for row in sheet.iter_rows(values_only=True):
                raw_rows.append(["" if cell is None else str(cell) for cell in row])
                if len(raw_rows) >= CSV_PROFILE_ROWS + 1:
                    break
            if not raw_rows:
                continue
            header = raw_rows[0]
            data = raw_rows[1:]
            profiles = _profile_columns(header, data)
            sheets.append({"name": sheet.title, "row_count": len(data), "columns": profiles})
            lines.append("")
            lines.append(_profile_markdown(sheet.title, profiles, data[:CSV_HEAD_ROWS], notes))
            if data:
                lines.append("")
                lines.append("#### 前 5 行数据")
                lines.append("")
                lines.extend(_table_markdown(header, data[:CSV_HEAD_ROWS]))
    finally:
        workbook.close()
    if not sheets:
        raise ValueError("XLSX 没有可分析的表格数据")
    structured = {"sheets": sheets}
    return AdapterResult(
        adapter="openpyxl-profile",
        kind="spreadsheet_profile",
        text="\n".join(lines),
        structured=structured,
        notes=[*notes, "XLSX 引文无法做原文子串验证，需人工复核"],
        can_verify_quotes=False,
    )


def extract_with_adapter(path: Path, suffix: str) -> AdapterResult | None:
    """按扩展名路由到专用抽取器；返回 None 表示走原有通用文档抽取。"""
    if suffix == ".sql":
        return _sql_adapter(path)
    if suffix in CODE_GRAMMAR_SPECS:
        result = _code_adapter(path)
        if result is not None:
            return result
        return None
    if suffix == ".csv":
        return _csv_adapter(path)
    if suffix == ".xlsx":
        return _excel_adapter(path)
    return None
