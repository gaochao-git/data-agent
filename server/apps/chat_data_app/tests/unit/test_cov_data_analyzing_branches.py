"""ChatData query action branch coverage."""

from types import SimpleNamespace

import pytest

from apps.chat_data_app.services.query import actions as query_actions


def _context(*, datasource_id: str = "ds-1", user_id: str = "u1") -> query_actions.QueryActionContext:
    return query_actions.QueryActionContext(datasource_id=datasource_id, user_id=user_id)


def test_prepare_query_request_requires_exactly_one_of_dsl_sql():
    with pytest.raises(ValueError, match="必须且只能"):
        query_actions._prepare_query_request(dsl=None, sql="")
    with pytest.raises(ValueError, match="必须且只能"):
        query_actions._prepare_query_request(dsl={"metrics": []}, sql="select 1")


def test_prepare_query_request_rejects_non_object_and_embedded_sql():
    with pytest.raises(ValueError, match="dsl 必须是对象"):
        query_actions._prepare_query_request(dsl="plain text", sql=None)
    with pytest.raises(ValueError, match="sql 必须放在顶层"):
        query_actions._prepare_query_request(dsl={"sql": "select 1"}, sql=None)


def test_resolve_context_requires_semantic_config_and_datasource():
    with pytest.raises(ValueError, match="缺少指标集ID"):
        query_actions._resolve_query_context(
            action_context=_context(),
            semantic_config_id=" ",
            member_datasource_ids=None,
        )
    with pytest.raises(ValueError, match="未绑定数据源"):
        query_actions._resolve_query_context(
            action_context=_context(datasource_id=""),
            semantic_config_id="sc-1",
            member_datasource_ids=None,
        )


@pytest.mark.asyncio
async def test_validate_dashboard_accepts_list_with_card_config(monkeypatch):
    async def _validate(**_kwargs):
        return {"valid": True, "valid_count": 1, "panels": [{"card": 1}]}

    monkeypatch.setattr(query_actions, "validate_dashboard_spec_payload", _validate)
    result = await query_actions.validate_dashboard(
        dsl=[{"semantic_config_id": "sc-card"}],
        semantic_config_id=None,
        context=_context(),
    )
    assert result.payload["valid_count"] == 1


@pytest.mark.asyncio
async def test_validate_dsl_rejects_non_object_and_blank_config():
    with pytest.raises(ValueError, match="dsl 必须是对象"):
        await query_actions.validate_dsl(
            dsl="plain",
            semantic_config_id="sc-1",
            context=_context(),
        )
    with pytest.raises(ValueError, match="缺少 semantic_config_id"):
        await query_actions.validate_dsl(
            dsl={},
            semantic_config_id="",
            context=_context(),
        )


@pytest.mark.asyncio
async def test_validate_dashboard_requires_ids_or_dict_payload():
    with pytest.raises(ValueError, match="批量看板卡片缺少 semantic_config_id"):
        await query_actions.validate_dashboard(
            dsl=[{"card": 1}],
            semantic_config_id=None,
            context=_context(),
        )
    with pytest.raises(ValueError, match="dsl 必须是对象或数组"):
        await query_actions.validate_dashboard(
            dsl=42,
            semantic_config_id="sc-1",
            context=_context(),
        )


@pytest.mark.asyncio
async def test_check_yaml_reports_duplicate_names(monkeypatch):
    class _Manager:
        async def get_datasource_async(self, _datasource_id):
            return {"group_id": "g1"}

    async def _prepare(*_args, **_kwargs):
        return [], "重复模型名: a"

    monkeypatch.setattr(query_actions, "get_datasource_manager", lambda: _Manager())
    monkeypatch.setattr(query_actions, "prepare_ossie_import_models", _prepare)
    monkeypatch.setattr(query_actions, "get_semantic_config_service", lambda: SimpleNamespace())

    result = await query_actions.check_yaml(yaml_content="models: []", context=_context())
    assert result.payload["stage"] == "duplicate_names"
    assert result.payload["error"] == "重复模型名: a"
