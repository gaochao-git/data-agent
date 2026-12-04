"""ChatData query action branch coverage."""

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
