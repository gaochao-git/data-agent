"""semantic_config_service 分支补测：字典合并、批量生成、导入校验与质量检查降级。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from apps.chat_data_app.services.semantic.run import semantic_config_service as mod
from apps.chat_data_app.services.semantic.run.semantic_config_service import SemanticConfigService


class _Manager:
    def __init__(self, datasource=None, column_dicts=None, column_dict_error=None):
        self.datasource = datasource
        self.column_dicts = column_dicts or {}
        self.column_dict_error = column_dict_error

    async def get_datasource_async(self, _datasource_id):
        return self.datasource

    async def get_datasource_meta_async(self, _datasource_id):
        return self.datasource

    async def get_datasource_column_dicts_async(self, _datasource_id):
        if self.column_dict_error:
            raise self.column_dict_error
        return self.column_dicts


class _Dao:
    def __init__(self, configs=None, *, upsert_many_result=True, upsert_result=True):
        self.configs = [dict(config) for config in configs or []]
        self.upsert_many_result = upsert_many_result
        self.upsert_result = upsert_result
        self.batch_calls: list[tuple] = []

    async def get_by_group_id_async(self, _group_id, _user_id=""):
        return [dict(config) for config in self.configs]

    async def upsert_many_async(self, _group_id, configs):
        return self.upsert_many_result

    async def upsert_async(self, _group_id, _config):
        return self.upsert_result

    async def batch_update_enabled_async(self, group_id, config_ids, enabled, update_by="", update_by_name=""):
        self.batch_calls.append((group_id, list(config_ids), enabled, update_by, update_by_name))
        return len(config_ids)


def _service(manager=None, dao=None):
    return SemanticConfigService(manager or _Manager(), dao or _Dao())


class _FakeImport:
    def __init__(self, name="model", *, importable=True, column_dicts=None):
        self.name = name
        self.importable = importable
        self.metrics = []
        self.dimensions = []
        self.relationships = []
        self.column_dicts = column_dicts or []
        self.errors: list[str] = []
        self.validation_error = ""
        self.existing_config = None
        self.conflict_locked = False
        self.bumps = 0

    def bump(self, _key):
        self.bumps += 1


def test_column_dict_has_enum_mapping_handles_non_list_and_blank_values():
    assert mod.column_dict_has_enum_mapping(None) is False
    assert mod.column_dict_has_enum_mapping({"enum_values": "x"}) is False
    assert mod.column_dict_has_enum_mapping({"enum_values": [{"value": " "}, "bad"]}) is False
    assert mod.column_dict_has_enum_mapping({"enum_values": [{"value": "A"}]}) is True


def test_collect_enum_dim_dicts_skips_non_enum_and_duplicate_keys():
    dimensions = [
        {"logical_type": "text", "table": "t", "column": "x"},
        {"logical_type": "enum", "table": "t", "column": "c"},
        {"logical_type": "ENUM", "table": "t", "column": "c"},
    ]
    column_dicts = {("t", "c"): {"enum_values": [{"value": "A"}]}}

    raw = asyncio.run(mod._collect_enum_dim_dicts(object(), "ds", dimensions, column_dicts))

    assert raw == {("t", "c"): {"enum_values": [{"value": "A"}]}}


def test_collect_enum_dim_dicts_falls_back_to_manager_lookup():
    class _LookupManager:
        calls: list[tuple] = []

        async def get_column_dict_async(self, datasource_id, table, column):
            self.calls.append((datasource_id, table, column))
            return {"enum_values": [{"value": "A"}]}

    manager = _LookupManager()
    raw = asyncio.run(
        mod._collect_enum_dim_dicts(
            manager,
            "ds",
            [{"logical_type": "enum", "table": "t", "column": "c"}],
            None,
        )
    )

    assert raw == {("t", "c"): {"enum_values": [{"value": "A"}]}}
    assert manager.calls == [("ds", "t", "c")]


def test_validate_semantic_logical_types_degrades_when_global_enum_resolution_fails(monkeypatch):
    async def boom(_raw):
        raise RuntimeError("enum store down")

    monkeypatch.setattr(mod.global_enum_service, "resolve_column_dicts_async", boom)
    dimensions = [{"logical_type": "enum", "name": "状态", "table": "t", "column": "c"}]
    column_dicts = {("t", "c"): {"enum_values": [{"value": "A"}]}}

    assert (
        asyncio.run(mod.validate_semantic_logical_types(object(), "ds", dimensions, column_dicts=column_dicts)) is None
    )


def test_validate_semantic_logical_types_returns_message_for_missing_enum_values(monkeypatch):
    async def identity(raw):
        return raw

    monkeypatch.setattr(mod.global_enum_service, "resolve_column_dicts_async", identity)
    dimensions = [{"logical_type": "enum", "name": "状态", "table": "t", "column": "c"}]

    message = asyncio.run(
        mod.validate_semantic_logical_types(object(), "ds", dimensions, column_dicts={("t", "c"): None})
    )

    assert message is not None
    assert "t.c" in message


def test_validate_semantic_logical_types_returns_none_without_enum_dimensions():
    assert asyncio.run(mod.validate_semantic_logical_types(object(), "ds", [{"logical_type": "text"}])) is None


def test_normalize_relationships_drops_incomplete_entries():
    normalized = SemanticConfigService._normalize_relationships(
        {
            "relationships": [
                {"left_table": "orders"},
                {"left_column": "order_id", "right_column": "order_id", "relationship_type": "one_to_many"},
            ]
        }
    )

    assert len(normalized["relationships"]) == 1
    assert normalized["relationships"][0]["join_conditions"] == [
        {"left_column": "order_id", "right_column": "order_id"}
    ]


def test_enrich_model_context_can_drop_tables():
    enriched = SemanticConfigService._enrich_model_context(
        {"tables": [{"table_name": "orders"}]},
        {"source_type": "hive"},
        include_tables=False,
    )

    assert "tables" not in enriched
    assert enriched["source_type"] == "hive"


def test_enrich_model_context_fills_tables_and_joins():
    enriched = SemanticConfigService._enrich_model_context(
        {},
        {"source_type": "hive", "ds_tables": [{"table_name": "orders"}]},
    )
    assert enriched["tables"] == [{"table_name": "orders"}]

    with_relations = SemanticConfigService._enrich_model_context({"relationships": [{"left_table": "a"}]}, {})
    assert with_relations["joins"] == [{"left_table": "a"}]


def test_merge_dimension_column_dict_fills_values_mapping_and_enum():
    merged = SemanticConfigService._merge_dimension_column_dict(
        {},
        {"enum_values": [{"value": "1", "label": "有效"}]},
    )

    assert merged["allowed_values"] == ["有效"]
    assert merged["mapping"] == {"有效": "1"}
    assert merged["logical_type"] == "enum"
    assert "枚举值" in merged["metadata_supplement"]


def test_merge_metric_column_dict_appends_supplement():
    merged = SemanticConfigService._merge_metric_column_dict({"name": "销售额"}, {"unit": "元"})

    assert merged["metadata_supplement"] == "单位：元"


def test_annotate_export_column_dicts_attaches_copies_only():
    config = {
        "dimensions": [{"table": "orders", "column": "status"}],
        "metrics": [{"table": "orders", "expression": "SUM(orders.amount)"}],
    }
    column_dicts = {
        ("orders", "status"): {"unit": "元"},
        ("orders", "amount"): {"unit": "分"},
    }

    annotated = SemanticConfigService.annotate_export_column_dicts(config, column_dicts)

    assert annotated["dimensions"][0]["_column_dict"] == {"unit": "元"}
    assert annotated["metrics"][0]["_column_dict"] == {"unit": "分"}
    assert "_column_dict" not in config["dimensions"][0]


def test_merge_dimension_column_dict_keeps_existing_values_and_logical_type():
    dimension = {
        "allowed_values": ["旧值"],
        "mapping": {"旧值": "1"},
        "logical_type": "text",
        "metadata_supplement": "已有说明",
    }
    column_dict = {"enum_values": [{"value": "1", "label": "新值"}], "storage_format": "", "unit": ""}

    merged = SemanticConfigService._merge_dimension_column_dict(dimension, column_dict)

    assert merged["allowed_values"] == ["旧值"]
    assert merged["mapping"] == {"旧值": "1"}
    assert merged["logical_type"] == "text"
    assert merged["metadata_supplement"].startswith("已有说明")


def test_merge_dimension_column_dict_skips_empty_supplement_and_incomplete_mapping():
    dimension = {"allowed_values": ["A", "B"], "mapping": {"A": "1"}}
    merged = SemanticConfigService._merge_dimension_column_dict(dimension, {"enum_values": []})

    assert "logical_type" not in merged
    assert "metadata_supplement" not in merged


def test_merge_metric_column_dict_skips_when_no_supplement():
    metric = {"name": "销售额", "metadata_supplement": "已有"}

    assert SemanticConfigService._merge_metric_column_dict(metric, {}) == {
        "name": "销售额",
        "metadata_supplement": "已有",
    }


def test_annotate_export_column_dicts_short_circuits_without_inputs():
    assert SemanticConfigService.annotate_export_column_dicts({}, {("t", "c"): {"unit": "元"}}) == {}

    config = {"dimensions": []}
    assert SemanticConfigService.annotate_export_column_dicts(config, {}) is config


def test_get_column_dicts_returns_raw_when_global_enum_resolution_fails(monkeypatch):
    raw = {("t", "c"): {"unit": "元"}}
    service = _service(_Manager(column_dicts=raw))

    async def boom(_raw):
        raise RuntimeError("enum store down")

    monkeypatch.setattr(mod.global_enum_service, "resolve_column_dicts_async", boom)

    assert asyncio.run(service.get_column_dicts_async("ds")) == raw


def test_name_exists_returns_false_for_blank_name():
    assert SemanticConfigService._name_exists([{"id": "1", "name": "x"}], "  ") is False
    assert SemanticConfigService._name_exists([{"id": "1", "name": "x"}], "x") is True
    assert SemanticConfigService._name_exists([{"id": "1", "name": "x"}], "x", exclude_id="1") is False


def test_process_basic_single_table_reports_validation_failure(monkeypatch):
    service = _service()

    async def invalid(*_args, **_kwargs):
        return "字段校验失败"

    monkeypatch.setattr(mod, "validate_semantic_config_for_save", invalid)

    status, payload = asyncio.run(
        service._process_basic_single_table(
            {"table_name": "orders", "columns": [{"name": "id", "mysql_type": "bigint"}]},
            group_id="group_a",
            datasource={"group_id": "group_a", "ds_tables": []},
            datasource_id="ds_a",
            table_columns_map={},
            configured_tables=set(),
            existing_names=set(),
            all_configs=[],
            create_by="",
            create_by_name="",
        )
    )

    assert (status, payload) == ("failed", "字段校验失败")


def test_process_basic_single_table_reports_generation_exception(monkeypatch):
    service = _service()

    def boom(*_args, **_kwargs):
        raise RuntimeError("build failed")

    monkeypatch.setattr(SemanticConfigService, "_build_basic_single_table_config", classmethod(boom))

    status, payload = asyncio.run(
        service._process_basic_single_table(
            {"table_name": "orders", "columns": []},
            group_id="group_a",
            datasource={"group_id": "group_a", "ds_tables": []},
            datasource_id="ds_a",
            table_columns_map={},
            configured_tables=set(),
            existing_names=set(),
            all_configs=[],
            create_by="",
            create_by_name="",
        )
    )

    assert (status, payload) == ("failed", "模型生成失败")


def test_persist_basic_configs_falls_back_when_batch_returns_false():
    service = _service(dao=_Dao(upsert_many_result=False))
    result = {"created": 0, "skipped": 0, "failed": 0, "items": []}

    asyncio.run(
        service._persist_basic_single_table_configs(
            "group_a",
            "ds_a",
            [("orders", {"id": "sc_1"})],
            result,
            ["orders"],
        )
    )

    assert result["created"] == 1
    assert result["items"] == [{"table": "orders", "status": "created", "semantic_config_id": "sc_1"}]


def test_persist_basic_configs_marks_failed_when_single_write_returns_false():
    service = _service(dao=_Dao(upsert_many_result=False, upsert_result=False))
    result = {"created": 0, "skipped": 0, "failed": 0, "items": []}

    asyncio.run(
        service._persist_basic_single_table_configs(
            "group_a",
            "ds_a",
            [("orders", {"id": "sc_1"})],
            result,
            ["orders"],
        )
    )

    assert result["failed"] == 1
    assert result["items"] == [{"table": "orders", "status": "failed", "reason": "写入失败"}]


def test_generate_skips_blank_and_duplicate_tables(monkeypatch):
    datasource = {
        "group_id": "group_a",
        "ds_tables": [
            {"table_name": ""},
            {"table_name": "orders", "columns": [{"name": "id", "mysql_type": "bigint"}]},
            {"table_name": "orders", "columns": [{"name": "id", "mysql_type": "bigint"}]},
        ],
    }
    service = _service(_Manager(datasource=datasource))

    async def valid(*_args, **_kwargs):
        return None

    monkeypatch.setattr(mod, "validate_semantic_config_for_save", valid)

    result = asyncio.run(service.generate_basic_public_single_table_configs_async("ds_a"))

    assert result["created"] == 1
    assert [item["table"] for item in result["items"]] == ["orders"]


def test_generate_reports_failed_items(monkeypatch):
    datasource = {
        "group_id": "group_a",
        "ds_tables": [{"table_name": "orders", "columns": [{"name": "id", "mysql_type": "bigint"}]}],
    }
    service = _service(_Manager(datasource=datasource))

    async def invalid(*_args, **_kwargs):
        return "字段校验失败"

    monkeypatch.setattr(mod, "validate_semantic_config_for_save", invalid)

    result = asyncio.run(service.generate_basic_public_single_table_configs_async("ds_a"))

    assert result["failed"] == 1
    assert result["items"][0]["reason"] == "字段校验失败"


def test_set_generation_item_replaces_existing_entry():
    result = {"items": [{"table": "orders", "status": "skipped"}]}

    SemanticConfigService._set_generation_item(
        result,
        "orders",
        {"table": "orders", "status": "created", "semantic_config_id": "sc_1"},
        ["orders"],
    )

    assert result["items"][0]["status"] == "created"


def test_config_physical_tables_ignores_invalid_entries():
    tables = SemanticConfigService._config_physical_tables(
        {
            "metrics": ["bad", {"table": "metrics_table"}],
            "dimensions": [{"table": "dimensions_table"}],
            "relationships": [{"left_table": "left_table", "right_table": " "}, "bad"],
        }
    )

    assert tables == {"metrics_table", "dimensions_table", "left_table"}


def test_build_basic_single_table_config_skips_invalid_columns():
    config = SemanticConfigService._build_basic_single_table_config(
        {
            "table_name": "orders",
            "columns": ["bad", {"name": ""}, {"name": "created_at", "mysql_type": "date"}],
        },
        name="orders基础模型",
        create_by="",
        create_by_name="",
    )

    assert [item["column"] for item in config["dimensions"]] == ["created_at"]
    assert config["dimensions"][0]["logical_type"] == "date"


def test_unique_dimension_name_and_logical_type_edge_cases():
    assert SemanticConfigService._unique_dimension_name("状态", {"状态", "状态2"}) == "状态3"
    assert SemanticConfigService._infer_basic_logical_type("time") == "date"
    assert SemanticConfigService._infer_basic_logical_type("timestamp") == "datetime"
    assert SemanticConfigService._infer_basic_logical_type("varchar") == "text"


def test_batch_toggle_with_only_settled_ids_skips_database_update():
    dao = _Dao(
        [
            {"id": "sc_1", "name": "公共", "scope_type": "public", "enabled": True},
            {"id": "sc_2", "name": "公共2", "scope_type": "public", "enabled": True},
        ]
    )
    manager = _Manager(datasource={"group_id": "group_a"})
    service = _service(manager, dao)

    result = asyncio.run(
        service.batch_toggle_enabled_async(
            "ds_a",
            ["sc_1", "sc_2"],
            True,
            user_id="u1",
            admin_manage=True,
        )
    )

    assert result["updated_count"] == 2
    assert dao.batch_calls == []


def test_add_table_physical_columns_ignores_invalid_shapes():
    columns: set[tuple[str, str]] = set()

    mod._add_table_physical_columns(columns, "bad")
    mod._add_table_physical_columns(columns, {"table_name": "", "columns": [{"name": "c"}]})
    mod._add_table_physical_columns(
        columns,
        {"table_name": "orders", "columns": ["bad", {"name": ""}, {"name": "id"}]},
    )

    assert columns == {("orders", "id")}


def test_prepare_ossie_import_models_rejects_duplicate_names(monkeypatch):
    class _Importer:
        def import_yaml(self, _yaml):
            return [_FakeImport("重复模型"), _FakeImport("重复模型")]

    monkeypatch.setattr(mod, "OssieToChatDataImporter", _Importer)

    imports, error = asyncio.run(mod.prepare_ossie_import_models(object(), {"group_id": "group_a"}, "ds_a", "yaml"))

    assert imports == []
    assert "重名模型" in error


def test_apply_physical_validation_degrades_when_dictionary_load_fails(monkeypatch):
    class _BrokenManager:
        async def get_datasource_column_dicts_async(self, _datasource_id):
            raise RuntimeError("dict down")

    called: list[str] = []

    async def validate(*_args, **_kwargs):
        called.append("validate")
        return None

    monkeypatch.setattr(mod, "validate_semantic_config_for_save", validate)
    item = _FakeImport(importable=False)

    asyncio.run(mod._apply_physical_validation([item], _BrokenManager(), "ds_a", {"ds_tables": []}, {}, set()))

    assert called == []
    assert item.bumps == 0


def test_apply_physical_validation_degrades_when_enum_resolution_fails(monkeypatch):
    class _Manager:
        async def get_datasource_column_dicts_async(self, _datasource_id):
            return {("t", "c"): {"enum_values": [{"value": "A"}]}}

    async def boom(_raw):
        raise RuntimeError("enum down")

    async def validate(*_args, **_kwargs):
        return "bad"

    monkeypatch.setattr(mod.global_enum_service, "resolve_column_dicts_async", boom)
    monkeypatch.setattr(mod, "validate_semantic_config_for_save", validate)
    item = _FakeImport(importable=True)

    asyncio.run(mod._apply_physical_validation([item], _Manager(), "ds_a", {"ds_tables": []}, {}, set()))

    assert item.bumps == 1
    assert item.errors == ["bad"]
    assert item.validation_error == "bad"


def test_quality_findings_for_save_degrades_when_single_checker_raises(monkeypatch):
    async def physical(*_args, **_kwargs):
        return set()

    class _Checker:
        def check_config(self, *_args, **_kwargs):
            raise RuntimeError("checker down")

    class _Service:
        async def get_configs_async(self, *_args, **_kwargs):
            return []

    monkeypatch.setattr(mod, "load_semantic_physical_columns", physical)
    monkeypatch.setattr(mod, "get_semantic_quality_checker", lambda: _Checker())

    findings = asyncio.run(
        mod.quality_findings_for_save(
            object(),
            "ds_a",
            name="模型",
            metrics=[],
            dimensions=[],
            semantic_service=_Service(),
        )
    )

    assert findings == []


def test_quality_findings_for_save_degrades_when_cross_check_fails(monkeypatch):
    async def physical(*_args, **_kwargs):
        return set()

    class _Checker:
        def check_config(self, *_args, **_kwargs):
            return SimpleNamespace(to_payload=lambda: {"findings": []})

    class _Service:
        async def get_configs_async(self, *_args, **_kwargs):
            raise RuntimeError("db down")

    monkeypatch.setattr(mod, "load_semantic_physical_columns", physical)
    monkeypatch.setattr(mod, "get_semantic_quality_checker", lambda: _Checker())

    findings = asyncio.run(
        mod.quality_findings_for_save(
            object(),
            "ds_a",
            name="模型",
            metrics=[],
            dimensions=[],
            semantic_service=_Service(),
        )
    )

    assert findings == []


def test_fill_ossie_column_dicts_raises_when_physical_column_missing():
    class _Manager:
        async def fill_column_dict_async(self, *_args, **_kwargs):
            return None

    item = _FakeImport(column_dicts=[{"table": "orders", "column": "status", "dict": {"unit": "元"}}])

    with pytest.raises(mod.OssieImportWriteError, match="物理字段不存在"):
        asyncio.run(mod.fill_ossie_column_dicts(item, _Manager(), "ds_a", "u1", "张三"))


def test_fill_ossie_column_dicts_skips_empty_and_returns_filled_entries():
    class _Manager:
        def __init__(self):
            self.results = [{}, {"unit": "元"}]

        async def fill_column_dict_async(self, *_args, **_kwargs):
            return self.results.pop(0)

    item = _FakeImport(
        column_dicts=[
            {"table": "orders", "column": "status", "dict": {}},
            {"table": "orders", "column": "amount", "dict": {"unit": "元"}},
        ]
    )

    filled = asyncio.run(mod.fill_ossie_column_dicts(item, _Manager(), "ds_a", "u1", "张三"))

    assert filled == [{"table": "orders", "column": "amount", "fields": {"unit": "元"}}]
