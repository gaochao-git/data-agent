"""派生属性表达式校验与编译。

派生属性表达式只处理当前对象行内的标量计算，不承担关系遍历或聚合。
校验和编译都基于 sqlglot AST，避免用正则判断 SQL 结构。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, cast

import sqlglot
from sqlglot import exp

MAX_EXPRESSION_LENGTH = 4000

_UNSAFE_TEXT_PATTERN = re.compile(
    r";|--|/\*|\*/|\b(?:INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE|MERGE|CALL|EXECUTE)\b",
    re.IGNORECASE,
)
_FORBIDDEN_NODE_KEYS = {
    "command",
    "copy",
    "create",
    "cte",
    "delete",
    "drop",
    "insert",
    "merge",
    "pragma",
    "rollback",
    "select",
    "set",
    "subquery",
    "transaction",
    "truncate",
    "union",
    "update",
    "use",
    "window",
}
_ALLOWED_ANONYMOUS_FUNCTIONS = {
    "coalesce",
    "current_date",
    "current_timestamp",
    "date_add",
    "date_format",
    "date_sub",
    "datediff",
    "day",
    "ifnull",
    "length",
    "lower",
    "ltrim",
    "month",
    "now",
    "nvl",
    "replace",
    "right",
    "round",
    "rtrim",
    "substr",
    "substring",
    "timetostr",
    "trim",
    "upper",
    "year",
}
_ALLOWED_FUNCTION_KEYS = {
    "case",
    "cast",
    "coalesce",
    "concat",
    "currentdate",
    "currenttimestamp",
    "dateadd",
    "datediff",
    "datesub",
    "day",
    "if",
    "length",
    "lower",
    "ltrim",
    "month",
    "nullif",
    "round",
    "rtrim",
    "substring",
    "timetostr",
    "trim",
    "trycast",
    "tsordstodate",
    "tsordstotimestamp",
    "upper",
    "year",
}


class DerivationExpressionError(ValueError):
    """派生属性表达式无法通过结构校验或编译。"""


def _parse_expression(expression: str) -> exp.Expression:
    text = str(expression or "").strip()
    if not text:
        raise DerivationExpressionError("派生属性表达式不能为空")
    if len(text) > MAX_EXPRESSION_LENGTH:
        raise DerivationExpressionError(f"派生属性表达式不能超过 {MAX_EXPRESSION_LENGTH} 字符")
    if _UNSAFE_TEXT_PATTERN.search(text):
        raise DerivationExpressionError("派生属性表达式只允许单条只读标量表达式")
    try:
        parsed = sqlglot.parse(text, read="mysql")
    except sqlglot.errors.ParseError as err:
        raise DerivationExpressionError(f"派生属性表达式语法非法: {err}") from err
    if len(parsed) != 1 or parsed[0] is None:
        raise DerivationExpressionError("派生属性表达式必须且只能是一条表达式")
    tree = parsed[0]
    if isinstance(tree, exp.Query):
        raise DerivationExpressionError("派生属性表达式不能是查询或子查询")
    return cast(exp.Expression, tree)


def _column_name(column: exp.Column) -> str:
    if column.table:
        raise DerivationExpressionError("派生属性表达式只能引用当前对象字段，不能带表名或关系前缀")
    name = str(column.name or "").strip()
    if not name:
        raise DerivationExpressionError("派生属性表达式包含空字段引用")
    return name


def _validate_node_structure(node: exp.Expr) -> None:
    """校验单个 AST 节点不属于查询、聚合、通配符或未授权函数。"""
    key = str(getattr(node, "key", "") or "").lower()
    if key in _FORBIDDEN_NODE_KEYS:
        raise DerivationExpressionError("派生属性表达式不允许查询、子查询、窗口函数或写操作")
    if isinstance(node, exp.AggFunc):
        raise DerivationExpressionError("派生属性表达式不允许聚合函数；关系聚合请使用 object_dsl.aggregate")
    if isinstance(node, exp.Star):
        raise DerivationExpressionError("派生属性表达式不允许 *")
    if isinstance(node, exp.Anonymous):
        function_name = str(node.name or "").strip().lower()
        if function_name not in _ALLOWED_ANONYMOUS_FUNCTIONS:
            raise DerivationExpressionError(f"派生属性表达式不支持函数: {function_name or '?'}")
    elif isinstance(node, exp.Func):
        function_name = str(node.key or "").strip().lower()
        if function_name not in _ALLOWED_FUNCTION_KEYS:
            raise DerivationExpressionError(f"派生属性表达式不支持函数: {function_name or '?'}")


def _referenced_column(node: exp.Expr, allowed_properties: set[str] | None) -> str | None:
    """返回节点引用的合法当前对象字段；非字段节点返回 None。"""
    if not isinstance(node, exp.Column):
        return None
    name = _column_name(node)
    if allowed_properties is not None and name not in allowed_properties:
        raise DerivationExpressionError(f"派生属性表达式引用了未定义或不可计算的字段: {name}")
    return name


def _validate_ast(tree: exp.Expression, allowed_properties: set[str] | None) -> list[str]:
    referenced: list[str] = []
    for node in tree.walk():
        _validate_node_structure(node)
        name = _referenced_column(node, allowed_properties)
        if name is not None and name not in referenced:
            referenced.append(name)
    if not referenced:
        raise DerivationExpressionError("派生属性表达式至少需要引用一个当前对象字段")
    return referenced


def validate_derivation_expression(expression: str, allowed_properties: set[str]) -> list[str]:
    """校验表达式语法、可引用字段和 SQL 能力边界，返回引用的逻辑属性名。"""
    tree = _parse_expression(expression)
    return _validate_ast(tree, allowed_properties)


def parse_derivation_expression_columns(expression: str) -> list[str]:
    """只校验表达式结构和 SQL 能力边界，返回其中引用的逻辑属性名。"""
    tree = _parse_expression(expression)
    return _validate_ast(tree, None)


def _replace_column(column: exp.Column, property_to_physical: Mapping[str, str]) -> exp.Expression:
    name = _column_name(column)
    physical_name = str(property_to_physical.get(name) or "").strip()
    if not physical_name:
        raise DerivationExpressionError(f"派生属性表达式引用的字段未绑定物理列: {name}")
    return exp.column(physical_name, quoted=True)


def compile_derivation_expression(expression: str, property_to_physical: Mapping[str, str]) -> str:
    """把逻辑属性名表达式编译成已引用物理列的 SQL 标量表达式。"""
    tree = _parse_expression(expression)
    _validate_ast(tree, set(property_to_physical))
    compiled = tree.transform(
        lambda node: _replace_column(node, property_to_physical) if isinstance(node, exp.Column) else node
    )
    return compiled.sql(dialect="mysql", comments=False)


def validate_expression_binding(
    properties: list[dict[str, Any]],
    column_mappings: Mapping[str, Any],
) -> None:
    """校验对象上所有表达式派生都能由当前物理列映射编译。"""
    for item in properties:
        derivation = item.get("derivation")
        if not isinstance(derivation, dict) or str(derivation.get("kind") or "") != "expression":
            continue
        property_name = str(item.get("property_name") or "").strip()
        logical_by_property = {
            str(name): str(logical_name)
            for name, logical_name in column_mappings.items()
            if str(name).strip() and str(logical_name).strip()
        }
        validate_derivation_expression(str(derivation.get("expression") or ""), set(logical_by_property))
        compile_derivation_expression(str(derivation.get("expression") or ""), logical_by_property)
        if property_name in logical_by_property:
            raise DerivationExpressionError(f"派生属性不能映射物理列: {property_name}")


__all__ = [
    "DerivationExpressionError",
    "MAX_EXPRESSION_LENGTH",
    "compile_derivation_expression",
    "parse_derivation_expression_columns",
    "validate_derivation_expression",
    "validate_expression_binding",
]
