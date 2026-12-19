from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from openpyxl import Workbook

from apps.agent_app.agent_admin.services import knowledge_source_adapters as adapters
from apps.agent_app.agent_admin.services import knowledge_wiki_compiler as compiler
from apps.agent_app.agent_admin.services.knowledge_service import KnowledgeBaseService, KnowledgeService

SQL_DDL = """\
CREATE TABLE departments (
  id BIGINT NOT NULL PRIMARY KEY COMMENT '部门ID',
  parent_id BIGINT NULL COMMENT '上级部门ID',
  name VARCHAR(100) NOT NULL,
  CONSTRAINT fk_departments_parent FOREIGN KEY (parent_id) REFERENCES departments(id)
);
CREATE TABLE users (
  id BIGINT NOT NULL PRIMARY KEY,
  department_id BIGINT NOT NULL
);
ALTER TABLE users ADD CONSTRAINT fk_users_department FOREIGN KEY (department_id) REFERENCES departments(id);
CREATE TABLE user_roles (
  user_id BIGINT NOT NULL,
  role_id BIGINT NOT NULL,
  PRIMARY KEY (user_id, role_id),
  CONSTRAINT fk_user_roles_user FOREIGN KEY (user_id) REFERENCES users(id)
);
"""


def test_sql_adapter_extracts_schema_constraints_and_alter_foreign_keys(tmp_path) -> None:
    path = tmp_path / "schema.sql"
    path.write_text(SQL_DDL, encoding="utf-8")

    result = adapters.extract_with_adapter(path, ".sql")
    assert result is not None
    assert result.adapter == "sqlglot"
    assert result.kind == "sql_schema"
    tables = {table["name"]: table for table in result.structured["tables"]}

    assert set(tables) == {"departments", "users", "user_roles"}
    dept_id = next(column for column in tables["departments"]["columns"] if column["name"] == "id")
    assert dept_id["primary_key"] is True
    assert dept_id["nullable"] is False
    assert dept_id["comment"] == "部门ID"
    assert tables["departments"]["foreign_keys"][0]["ref_table"] == "departments"
    assert tables["users"]["foreign_keys"][0]["columns"] == ["department_id"]
    assert tables["users"]["foreign_keys"][0]["ref_table"] == "departments"
    assert tables["user_roles"]["primary_key"] == ["user_id", "role_id"]
    assert all(column["primary_key"] for column in tables["user_roles"]["columns"][:2])
    assert "### users" in result.text
    assert "外键" in result.text


@pytest.mark.asyncio
async def test_sql_evidence_keeps_original_text_for_quote_validation(tmp_path) -> None:
    path = tmp_path / "schema.sql"
    path.write_text(SQL_DDL, encoding="utf-8")

    evidence = await compiler.extract_source_evidence(path)

    assert evidence.adapter == "sqlglot"
    assert evidence.kind == "sql_schema"
    assert "CREATE TABLE departments" in evidence.quote_text
    assert evidence.structured["tables"]
    assert compiler._valid_quotes(["id BIGINT NOT NULL PRIMARY KEY COMMENT '部门ID'"], evidence) == [
        "id BIGINT NOT NULL PRIMARY KEY COMMENT '部门ID'"
    ]


def test_code_adapter_uses_tree_sitter_ast(tmp_path) -> None:
    path = tmp_path / "sample.py"
    path.write_text(
        "import os\nfrom pathlib import Path\n\n"
        "class Greeter:\n"
        "    def hello(self, name):\n"
        "        return name\n\n"
        "def main():\n"
        "    return Greeter().hello('x')\n",
        encoding="utf-8",
    )

    result = adapters.extract_with_adapter(path, ".py")

    assert result is not None
    assert result.adapter == "tree-sitter"
    assert result.kind == "code_ast"
    names = {item["name"] for item in result.structured["definitions"]}
    assert {"Greeter", "hello", "main"} <= names
    assert len(result.structured["imports"]) == 2
    assert result.structured["has_parse_error"] is False
    assert "## 源码" in result.text


def test_csv_adapter_profiles_numeric_and_null_rate(tmp_path) -> None:
    path = tmp_path / "data.csv"
    path.write_text("id,amount,note\n1,12.5,ok\n2,99,\n", encoding="utf-8")

    result = adapters.extract_with_adapter(path, ".csv")

    assert result is not None
    columns = {item["name"]: item for item in result.structured["columns"]}
    assert columns["id"]["inferred_type"] == "integer"
    assert columns["amount"]["inferred_type"] == "number"
    assert columns["note"]["inferred_type"] == "string"
    assert columns["note"]["null_rate"] == 0.5
    assert result.structured["row_count"] == 2


def test_xlsx_adapter_profiles_each_sheet(tmp_path) -> None:
    path = tmp_path / "sales.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "销量"
    sheet.append(["id", "amount"])
    sheet.append([1, 2.5])
    sheet.append([2, 3])
    workbook.save(path)

    result = adapters.extract_with_adapter(path, ".xlsx")

    assert result is not None
    assert result.kind == "spreadsheet_profile"
    assert result.structured["sheets"][0]["name"] == "销量"
    columns = {item["name"]: item for item in result.structured["sheets"][0]["columns"]}
    assert columns["amount"]["inferred_type"] == "number"
    assert result.can_verify_quotes is False
    assert any("XLSX" in note for note in result.notes)


@pytest.mark.asyncio
async def test_sql_compile_saves_structured_extraction_sidecar(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_DATA_HOME", str(tmp_path))
    base = KnowledgeBaseService().create_base(name="demo")
    service = KnowledgeService(base["id"])
    raw = service.create_raw_from_file(
        filename="schema.sql",
        mime_type="text/plain",
        content=SQL_DDL.encode("utf-8"),
        relative_path="db/schema.sql",
    )
    plan = {
        "document": {"summary": "表结构摘要", "content": "## 表结构\n\n相关表说明。", "evidence": [], "warnings": []}
    }

    class FakeLLM:
        async def ainvoke(self, messages):
            return SimpleNamespace(content=json.dumps(plan, ensure_ascii=False))

    monkeypatch.setattr(compiler.model_runtime, "get_model_config", lambda: {"vlm": True})
    monkeypatch.setattr(compiler.model_runtime, "create_llm", lambda **kwargs: FakeLLM())
    result = await service.compile_wiki_from_raw(raw["id"], created_by="测试用户")

    assert result["adapter"] == "sqlglot"
    assert result["created"] == 1
    sidecar = service.root / "raw" / "extracted" / f"{raw['id']}.json"
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["adapter"] == "sqlglot"
    assert payload["structured"]["tables"]
