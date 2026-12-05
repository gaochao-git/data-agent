"""智能体人工评测集与测试记录服务测试。"""

import asyncio
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.chat_data_app.services.evaluation_service import EvaluationNotFoundError, EvaluationService
from utils.models import Base, ChatDataAgentEvalCaseSet, ChatDataAgentEvalRun

CASE_MARKDOWN = """
# 销售问答评测
case1:
问题: 订单数量是多少？
答案: 5000

case2:
问题: 退款数量是多少？
答案: 12
"""


@pytest.fixture()
def harness():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def create_tables():
        async with engine.begin() as connection:
            await connection.run_sync(
                Base.metadata.create_all,
                tables=[ChatDataAgentEvalCaseSet.__table__, ChatDataAgentEvalRun.__table__],
            )

    asyncio.run(create_tables())
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def get_test_session():
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    service = EvaluationService(session_context=get_test_session)
    yield service
    asyncio.run(engine.dispose())


@pytest.mark.asyncio
async def test_case_set_stores_markdown_without_parsing_it(harness):
    saved = await harness.save_case_set(
        case_set_id="sales-review",
        case_set_name="销售问答评测",
        case_markdown=CASE_MARKDOWN,
        user_id="tester-1",
        username="测试人员一",
    )

    assert saved["case_markdown"] == CASE_MARKDOWN.strip()
    assert "case_count" not in saved
    assert "parse_error" not in saved
    assert "cases" not in saved

    listed = await harness.list_case_sets()
    assert listed[0]["case_set_name"] == "销售问答评测"
    assert listed[0]["create_by_name"] == "测试人员一"
    assert listed[0]["update_by_name"] == "测试人员一"
    assert "case_markdown" not in listed[0]


@pytest.mark.asyncio
async def test_run_keeps_task_environment_and_result_as_text(harness):
    await harness.save_case_set(
        case_set_id="sales-review",
        case_set_name="销售问答评测",
        case_markdown=CASE_MARKDOWN,
        user_id="tester-1",
        username="测试人员一",
    )
    created = await harness.create_run(
        case_set_id="sales-review",
        task_description="验证本体查询功能准确率",
        user_id="tester-1",
        username="测试人员一",
    )

    assert created["task_description"] == "验证本体查询功能准确率"
    assert created["env_description"] == ""
    assert created["task_status"] == "not_started"
    assert created["task_result"] == ""
    assert created["create_by_name"] == "测试人员一"
    assert created["update_by_name"] == "测试人员一"

    saved = await harness.save_run(
        run_id=created["run_id"],
        task_description="验证本体查询功能准确率",
        env_description="生产同版本 / qwen / 数据源 A",
        task_status="in_progress",
        task_result="问题1：通过\n问题2：金额不一致",
        user_id="tester-2",
        username="测试人员二",
    )

    assert saved["task_description"] == "验证本体查询功能准确率"
    assert saved["env_description"] == "生产同版本 / qwen / 数据源 A"
    assert saved["task_status"] == "in_progress"
    assert saved["task_result"] == "问题1：通过\n问题2：金额不一致"
    assert saved["create_by_name"] == "测试人员一"
    assert saved["update_by_name"] == "测试人员二"

    completed = await harness.update_task_status(
        run_id=created["run_id"],
        task_status="completed",
        user_id="tester-3",
        username="测试人员三",
    )

    assert completed is not None
    assert completed["task_status"] == "completed"
    assert completed["update_by_name"] == "测试人员三"

    listed = await harness.list_runs(case_set_id="sales-review", page=1, page_size=20)
    assert listed["total"] == 1
    assert listed["runs"][0]["task_status"] == "completed"
    assert listed["runs"][0]["task_result"] == "问题1：通过\n问题2：金额不一致"
    assert listed["runs"][0]["create_by_name"] == "测试人员一"
    assert listed["runs"][0]["update_by_name"] == "测试人员三"


@pytest.mark.asyncio
async def test_run_can_save_description_before_result_is_available(harness):
    await harness.save_case_set(
        case_set_id="draft-review",
        case_set_name="待执行评测",
        case_markdown=CASE_MARKDOWN,
        user_id="tester-1",
        username="测试人员一",
    )
    created = await harness.create_run(
        case_set_id="draft-review",
        task_description="验证待执行任务",
        user_id="tester-1",
        username="测试人员一",
    )

    saved = await harness.save_run(
        run_id=created["run_id"],
        task_description="验证待执行任务",
        env_description="测试环境已准备，等待执行",
        task_status="not_started",
        task_result="",
        user_id="tester-1",
        username="测试人员一",
    )

    assert saved["task_description"] == "验证待执行任务"
    assert saved["env_description"] == "测试环境已准备，等待执行"
    assert saved["task_status"] == "not_started"
    assert saved["task_result"] == ""


@pytest.mark.asyncio
async def test_evaluation_resources_are_soft_deleted_and_not_found_is_explicit(harness):
    await harness.save_case_set(
        case_set_id="delete-review",
        case_set_name="待删除评测",
        case_markdown=CASE_MARKDOWN,
        user_id="tester-1",
        username="测试人员一",
    )
    created = await harness.create_run(
        case_set_id="delete-review",
        task_description="删除流程验证",
        user_id="tester-1",
        username="测试人员一",
    )

    assert await harness.delete_case_set(
        case_set_id="delete-review",
        user_id="tester-1",
        username="测试人员一",
    )
    assert await harness.get_case_set("delete-review") is None
    assert await harness.get_run(created["run_id"]) is not None

    assert await harness.delete_run(
        run_id=created["run_id"],
        user_id="tester-1",
        username="测试人员一",
    )
    assert await harness.get_run(created["run_id"]) is None

    with pytest.raises(EvaluationNotFoundError, match="评测集不存在"):
        await harness.create_run(
            case_set_id="missing",
            task_description="不存在的评测集",
            user_id="tester-1",
            username="测试人员一",
        )
    with pytest.raises(EvaluationNotFoundError, match="测试记录不存在"):
        await harness.save_run(
            run_id="missing",
            task_description="测试任务",
            env_description="测试环境",
            task_status="completed",
            task_result="结果",
            user_id="tester-1",
            username="测试人员一",
        )
    with pytest.raises(EvaluationNotFoundError, match="测试记录不存在"):
        await harness.update_task_status(
            run_id="missing",
            task_status="completed",
            user_id="tester-1",
            username="测试人员一",
        )
