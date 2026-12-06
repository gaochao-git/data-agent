"""ChatData 智能体评测管理路由。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from auth import get_current_user as _get_current_user
from utils.error_codes import ErrorCode
from utils.logger import get_logger
from utils.response import business_response, error_response

from ...agent_admin.schema import (
    AgentEvaluationCaseSetSaveRequest,
    AgentEvaluationRunCreateRequest,
    AgentEvaluationRunSaveRequest,
    AgentEvaluationTaskStatusUpdateRequest,
)
from ...agent_admin.services.evaluation_service import EvaluationNotFoundError, build_evaluation_service
from .. import JSON_API_RESPONSES

logger = get_logger(__name__)

router = APIRouter(tags=["ChatData 智能体评测"], responses=JSON_API_RESPONSES)


def _operator(request: Request) -> tuple[str, str]:
    user = _get_current_user(request)
    return (
        str(getattr(user, "user_id", "") or ""),
        str(getattr(user, "username", "") or ""),
    )


def _error_response(error: Exception, code: ErrorCode, fallback: str) -> JSONResponse:
    if isinstance(error, EvaluationNotFoundError):
        return business_response(msg=str(error), code=ErrorCode.CHATDATA_NOT_FOUND, status="error")
    if not isinstance(error, ValueError):
        logger.error("%s: %s", fallback, error, exc_info=True)
    return error_response(error, code=code, fallback=fallback)


@router.get("/admin/agent-evaluations/case-sets")
async def list_agent_evaluation_case_sets(request: Request) -> JSONResponse:
    _operator(request)
    try:
        case_sets = await build_evaluation_service().list_case_sets()
        return business_response(data={"case_sets": case_sets}, msg="获取成功")
    except Exception as error:
        return _error_response(error, ErrorCode.CHATDATA_AGENT_EVAL_CASE_SET_LIST_FAILED, "获取评测集失败")


@router.post("/admin/agent-evaluations/case-sets")
async def save_agent_evaluation_case_set(
    body: AgentEvaluationCaseSetSaveRequest,
    request: Request,
) -> JSONResponse:
    user_id, username = _operator(request)
    try:
        data = await build_evaluation_service().save_case_set(
            case_set_id=body.case_set_id,
            case_set_name=body.case_set_name,
            cases=[case.model_dump() for case in body.cases],
            user_id=user_id,
            username=username,
        )
        return business_response(data=data, msg="保存成功")
    except Exception as error:
        return _error_response(error, ErrorCode.CHATDATA_AGENT_EVAL_CASE_SET_SAVE_FAILED, "保存评测集失败")


@router.get("/admin/agent-evaluations/case-sets/{case_set_id}")
async def get_agent_evaluation_case_set(case_set_id: str, request: Request) -> JSONResponse:
    _operator(request)
    try:
        data = await build_evaluation_service().get_case_set(case_set_id)
        if data is None:
            raise EvaluationNotFoundError("评测集不存在")
        return business_response(data=data, msg="获取成功")
    except Exception as error:
        return _error_response(error, ErrorCode.CHATDATA_NOT_FOUND, "获取评测集失败")


@router.delete("/admin/agent-evaluations/case-sets/{case_set_id}")
async def delete_agent_evaluation_case_set(case_set_id: str, request: Request) -> JSONResponse:
    user_id, username = _operator(request)
    try:
        deleted = await build_evaluation_service().delete_case_set(
            case_set_id=case_set_id,
            user_id=user_id,
            username=username,
        )
        if not deleted:
            raise EvaluationNotFoundError("评测集不存在")
        return business_response(msg="删除成功")
    except Exception as error:
        return _error_response(error, ErrorCode.CHATDATA_AGENT_EVAL_CASE_SET_DELETE_FAILED, "删除评测集失败")


@router.post("/admin/agent-evaluations/runs")
async def create_agent_evaluation_run(
    body: AgentEvaluationRunCreateRequest,
    request: Request,
) -> JSONResponse:
    user_id, username = _operator(request)
    try:
        data = await build_evaluation_service().create_run(
            case_set_id=body.case_set_id,
            task_description=body.task_description,
            user_id=user_id,
            username=username,
        )
        return business_response(data=data, msg="创建成功")
    except Exception as error:
        return _error_response(error, ErrorCode.CHATDATA_AGENT_EVAL_RUN_FAILED, "创建测试记录失败")


@router.get("/admin/agent-evaluations/runs")
async def list_agent_evaluation_runs(
    request: Request,
    case_set_id: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> JSONResponse:
    _operator(request)
    try:
        data = await build_evaluation_service().list_runs(
            case_set_id=case_set_id,
            page=page,
            page_size=page_size,
        )
        return business_response(data=data, msg="获取成功")
    except Exception as error:
        return _error_response(error, ErrorCode.CHATDATA_AGENT_EVAL_RUN_LIST_FAILED, "获取测试记录失败")


@router.get("/admin/agent-evaluations/runs/{run_id}")
async def get_agent_evaluation_run(run_id: str, request: Request) -> JSONResponse:
    _operator(request)
    try:
        data = await build_evaluation_service().get_run(run_id)
        if data is None:
            raise EvaluationNotFoundError("测试记录不存在")
        return business_response(data=data, msg="获取成功")
    except Exception as error:
        return _error_response(error, ErrorCode.CHATDATA_AGENT_EVAL_RUN_DETAIL_FAILED, "获取测试记录失败")


@router.put("/admin/agent-evaluations/runs/{run_id}")
async def save_agent_evaluation_run(
    run_id: str,
    body: AgentEvaluationRunSaveRequest,
    request: Request,
) -> JSONResponse:
    user_id, username = _operator(request)
    try:
        data = await build_evaluation_service().save_run(
            run_id=run_id,
            task_description=body.task_description,
            env_description=body.env_description,
            task_status=body.task_status,
            task_result=body.task_result,
            results=[item.model_dump() for item in body.results] if body.results is not None else None,
            user_id=user_id,
            username=username,
        )
        if data is None:
            raise EvaluationNotFoundError("测试记录不存在")
        return business_response(data=data, msg="保存成功")
    except Exception as error:
        return _error_response(error, ErrorCode.CHATDATA_AGENT_EVAL_RUN_FAILED, "保存测试结果失败")


@router.put("/admin/agent-evaluations/runs/{run_id}/status")
async def update_agent_evaluation_task_status(
    run_id: str,
    body: AgentEvaluationTaskStatusUpdateRequest,
    request: Request,
) -> JSONResponse:
    user_id, username = _operator(request)
    try:
        data = await build_evaluation_service().update_task_status(
            run_id=run_id,
            task_status=body.task_status,
            user_id=user_id,
            username=username,
        )
        if data is None:
            raise EvaluationNotFoundError("测试记录不存在")
        return business_response(data=data, msg="状态更新成功")
    except Exception as error:
        return _error_response(error, ErrorCode.CHATDATA_AGENT_EVAL_RUN_FAILED, "更新测试状态失败")


@router.delete("/admin/agent-evaluations/runs/{run_id}")
async def delete_agent_evaluation_run(run_id: str, request: Request) -> JSONResponse:
    user_id, username = _operator(request)
    try:
        deleted = await build_evaluation_service().delete_run(
            run_id=run_id,
            user_id=user_id,
            username=username,
        )
        if not deleted:
            raise EvaluationNotFoundError("测试记录不存在")
        return business_response(msg="删除成功")
    except Exception as error:
        return _error_response(error, ErrorCode.CHATDATA_AGENT_EVAL_RUN_DELETE_FAILED, "删除测试记录失败")
