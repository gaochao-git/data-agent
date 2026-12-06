"""智能体人工评测集与测试记录服务测试。"""

import asyncio
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.agent_app.agent_admin.services.evaluation_case_markdown import parse_case_markdown, render_case_markdown
from apps.agent_app.agent_admin.services.evaluation_service import EvaluationNotFoundError, EvaluationService
from utils.models import (
    Base,
    ChatDataAgentEvalCase,
    ChatDataAgentEvalCaseSet,
    ChatDataAgentEvalRun,
    ChatDataAgentEvalRunResult,
)

CASES = [
    {"case_no": "case1", "question_text": "订单数量是多少？", "expected_answer": "5000", "remark_text": ""},
    {
        "case_no": "case2",
        "question_text": "退款数量是多少？",
        "expected_answer": "12",
        "remark_text": "按退款完成时间统计",
    },
]


@pytest.fixture()
def harness():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def create_tables():
        async with engine.begin() as connection:
            await connection.run_sync(
                Base.metadata.create_all,
                tables=[
                    ChatDataAgentEvalCaseSet.__table__,
                    ChatDataAgentEvalCase.__table__,
                    ChatDataAgentEvalRun.__table__,
                    ChatDataAgentEvalRunResult.__table__,
                ],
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
async def test_case_set_stores_structured_cases(harness):
    saved = await harness.save_case_set(
        case_set_id="sales-review",
        case_set_name="销售问答评测",
        cases=CASES,
        user_id="tester-1",
        username="测试人员一",
    )

    assert saved["case_count"] == 2
    assert [item["case_no"] for item in saved["cases"]] == ["case1", "case2"]
    assert saved["cases"][0]["question_text"] == "订单数量是多少？"
    assert saved["cases"][1]["remark_text"] == "按退款完成时间统计"

    listed = await harness.list_case_sets()
    assert listed[0]["case_set_name"] == "销售问答评测"
    assert listed[0]["case_count"] == 2
    assert listed[0]["create_by_name"] == "测试人员一"
    assert listed[0]["update_by_name"] == "测试人员一"
    assert "cases" not in listed[0]

    detail = await harness.get_case_set("sales-review")
    assert [item["case_no"] for item in detail["cases"]] == ["case1", "case2"]


@pytest.mark.asyncio
async def test_save_case_set_replaces_and_revives_cases(harness):
    await harness.save_case_set(
        case_set_id="replace-review",
        case_set_name="替换评测",
        cases=CASES,
        user_id="tester-1",
        username="测试人员一",
    )

    replaced = await harness.save_case_set(
        case_set_id="replace-review",
        case_set_name="替换评测",
        cases=[
            {"case_no": "case1", "question_text": "订单数量（更新）", "expected_answer": "6000"},
            {"case_no": "case3", "question_text": "新增问题", "expected_answer": "3"},
        ],
        user_id="tester-2",
        username="测试人员二",
    )
    assert [item["case_no"] for item in replaced["cases"]] == ["case1", "case3"]
    assert replaced["cases"][0]["question_text"] == "订单数量（更新）"

    revived = await harness.save_case_set(
        case_set_id="replace-review",
        case_set_name="替换评测",
        cases=[
            {"case_no": "case2", "question_text": "恢复 case2", "expected_answer": "12"},
        ],
        user_id="tester-2",
        username="测试人员二",
    )
    assert [item["case_no"] for item in revived["cases"]] == ["case2"]
    assert revived["cases"][0]["question_text"] == "恢复 case2"


@pytest.mark.asyncio
async def test_save_case_set_validates_duplicate_and_empty_cases(harness):
    with pytest.raises(ValueError, match="编号重复"):
        await harness.save_case_set(
            case_set_id="invalid-review",
            case_set_name="非法评测",
            cases=[CASES[0], {**CASES[0]}],
            user_id="tester-1",
            username="测试人员一",
        )
    with pytest.raises(ValueError, match="至少需要一条"):
        await harness.save_case_set(
            case_set_id="empty-review",
            case_set_name="空评测",
            cases=[],
            user_id="tester-1",
            username="测试人员一",
        )


@pytest.mark.asyncio
async def test_save_case_set_fills_blank_case_no_without_collision(harness):
    saved = await harness.save_case_set(
        case_set_id="auto-review",
        case_set_name="自动编号",
        cases=[
            {"case_no": "", "question_text": "第一个问题", "expected_answer": "1"},
            {"case_no": "case1", "question_text": "显式编号", "expected_answer": "2"},
        ],
        user_id="tester-1",
        username="测试人员一",
    )
    assert [item["case_no"] for item in saved["cases"]] == ["case2", "case1"]


def test_parse_and_render_legacy_markdown():
    markdown = """
# 销售问答评测
case1:
问题: 订单数量是多少？
答案: 5000
case2：
问题：退款数量是多少？
答案：12
备注：按退款完成时间统计
"""
    cases = parse_case_markdown(markdown)
    assert [item["case_no"] for item in cases] == ["case1", "case2"]
    assert cases[1]["expected_answer"] == "12"
    assert cases[1]["remark_text"] == "按退款完成时间统计"

    rendered = render_case_markdown("销售问答评测", cases)
    reparsed = parse_case_markdown(rendered)
    assert reparsed == cases


@pytest.mark.asyncio
async def test_run_keeps_task_environment_and_result_as_text(harness):
    await harness.save_case_set(
        case_set_id="sales-review",
        case_set_name="销售问答评测",
        cases=CASES,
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
        cases=CASES,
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
        cases=CASES,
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


@pytest.mark.asyncio
async def test_create_run_snapshots_cases_for_accuracy(harness):
    await harness.save_case_set(
        case_set_id="snapshot-review",
        case_set_name="快照评测",
        cases=CASES,
        user_id="tester-1",
        username="测试人员一",
    )
    created = await harness.create_run(
        case_set_id="snapshot-review",
        task_description="验证结果快照",
        user_id="tester-1",
        username="测试人员一",
    )

    assert created["case_total"] == 2
    assert created["case_tested"] == 0
    assert created["case_passed"] == 0
    assert created["accuracy_rate"] is None
    assert [item["case_no"] for item in created["results"]] == ["case1", "case2"]

    detail = await harness.get_run(created["run_id"])
    assert detail["results"][0]["question_text"] == "订单数量是多少？"
    assert detail["results"][0]["expected_answer"] == "5000"
    assert detail["results"][0]["result_status"] == "not_run"


@pytest.mark.asyncio
async def test_save_run_results_computes_accuracy(harness):
    await harness.save_case_set(
        case_set_id="accuracy-review",
        case_set_name="准确率评测",
        cases=CASES,
        user_id="tester-1",
        username="测试人员一",
    )
    created = await harness.create_run(
        case_set_id="accuracy-review",
        task_description="统计准确率",
        user_id="tester-1",
        username="测试人员一",
    )

    saved = await harness.save_run(
        run_id=created["run_id"],
        task_description="统计准确率",
        env_description="dev",
        task_status="completed",
        task_result="整体说明",
        results=[
            {"case_no": "case1", "actual_answer": "5000", "result_status": "passed"},
            {
                "case_no": "case2",
                "actual_answer": "11",
                "result_status": "failed",
                "fail_reason": "少了 1 笔",
            },
        ],
        user_id="tester-1",
        username="测试人员一",
    )

    assert saved["case_passed"] == 1
    assert saved["case_failed"] == 1
    assert saved["case_tested"] == 2
    assert saved["accuracy_rate"] == 0.5

    listed = await harness.list_runs(case_set_id="accuracy-review", page=1, page_size=20)
    assert listed["runs"][0]["case_tested"] == 2
    assert listed["runs"][0]["accuracy_rate"] == 0.5


@pytest.mark.asyncio
async def test_save_run_results_validates_status_and_case_no(harness):
    await harness.save_case_set(
        case_set_id="validate-result-review",
        case_set_name="结果校验",
        cases=CASES,
        user_id="tester-1",
        username="测试人员一",
    )
    created = await harness.create_run(
        case_set_id="validate-result-review",
        task_description="结果校验",
        user_id="tester-1",
        username="测试人员一",
    )
    base = {
        "run_id": created["run_id"],
        "task_description": "结果校验",
        "env_description": "dev",
        "task_status": "in_progress",
        "task_result": "",
        "user_id": "tester-1",
        "username": "测试人员一",
    }

    with pytest.raises(ValueError, match="未填写实际结果"):
        await harness.save_run(
            **base,
            results=[{"case_no": "case1", "actual_answer": "", "result_status": "passed"}],
        )
    with pytest.raises(ValueError, match="不存在用例"):
        await harness.save_run(
            **base,
            results=[{"case_no": "missing", "actual_answer": "x", "result_status": "passed"}],
        )
