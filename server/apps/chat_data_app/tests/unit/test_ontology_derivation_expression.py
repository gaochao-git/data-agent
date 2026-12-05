"""表达式派生：当前对象行内标量计算的结构校验与物理列编译。"""

from __future__ import annotations

import pytest

from apps.chat_data_app.services.ontology.derivation_expression import (
    DerivationExpressionError,
    compile_derivation_expression,
    validate_derivation_expression,
    validate_expression_binding,
)


@pytest.mark.parametrize(
    "expression",
    [
        "CASE WHEN status = 'paid' THEN amount * 2 ELSE 0 END",
        "COALESCE(amount, 0) + 1",
        "LOWER(name)",
        "DATE_FORMAT(created_at, '%Y-%m')",
        "DATEDIFF(NOW(), created_at)",
    ],
)
def test_expression_supports_current_row_scalar_calculation(expression):
    assert validate_derivation_expression(
        expression,
        {"status", "amount", "name", "created_at"},
    )


def test_expression_compiles_logical_properties_to_physical_columns():
    compiled = compile_derivation_expression(
        "CASE WHEN status = 'paid' THEN amount * 2 ELSE 0 END",
        {"status": "order_status", "amount": "amount_value"},
    )
    assert compiled == "CASE WHEN `order_status` = 'paid' THEN `amount_value` * 2 ELSE 0 END"


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("SUM(amount)", "聚合函数"),
        ("(SELECT amount FROM orders)", "查询或子查询"),
        ("ROW_NUMBER() OVER (ORDER BY amount)", "窗口函数"),
        ("orders.amount + 1", "不能带表名"),
        ("missing + 1", "未定义或不可计算"),
        ("MD5(name)", "不支持函数"),
        ("amount; DROP TABLE orders", "单条只读标量表达式"),
        ("amount -- comment", "单条只读标量表达式"),
        ("*", "不允许 \\*"),
        ("100", "至少需要引用"),
    ],
)
def test_expression_rejects_queries_aggregates_relations_and_unsafe_sql(expression, message):
    with pytest.raises(DerivationExpressionError, match=message):
        validate_derivation_expression(expression, {"amount", "name"})


def test_expression_binding_requires_every_referenced_property_to_be_mapped():
    properties = [
        {
            "property_name": "discounted_amount",
            "derivation": {"kind": "expression", "expression": "amount * 0.8"},
        }
    ]
    validate_expression_binding(properties, {"amount": "amount_value"})
    with pytest.raises(DerivationExpressionError, match="未定义或不可计算"):
        validate_expression_binding(properties, {})


def test_expression_property_cannot_also_map_a_physical_column():
    properties = [
        {
            "property_name": "discounted_amount",
            "derivation": {"kind": "expression", "expression": "amount * 0.8"},
        }
    ]
    with pytest.raises(DerivationExpressionError, match="不能映射物理列"):
        validate_expression_binding(
            properties,
            {"amount": "amount_value", "discounted_amount": "discount_value"},
        )
