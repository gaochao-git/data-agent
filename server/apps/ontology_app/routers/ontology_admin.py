"""ChatData 本体管理路由（Admin）：对象类型/属性/关系类型三等实体的治理接口。

入口由 routes.py 的 service token 统一保护；管理权限由可信代理的前端入口控制
（与元数据管理模式一致）。写操作记录操作人四件套。破坏性变更与状态门禁在
service 层执行，本路由只做 HTTP 入参、权限入口、统一响应与异常→错误码映射。
"""

from __future__ import annotations

import functools
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from apps.ontology_app.schema import (
    OntologyObjectSearchRequest,
    OntologyObjectTypeOntologyRequest,
    OntologyObjectTypeStatusRequest,
    OntologyObjectTypeUpsertRequest,
    OntologyRelationTypeStatusRequest,
    OntologyRelationTypeUpsertRequest,
    OntologySourceBindingRequest,
    OntologyUpsertRequest,
)
from auth import get_current_user as _get_current_user
from utils.error_codes import ErrorCode
from utils.logger import get_logger
from utils.response import JSON_API_RESPONSES, business_response

from ..daos.ontology_dao import OntologyDao
from ..services.datasource.table_catalog import get_group_table_async
from ..services.ontology import (
    OntologyAlreadyExistsError,
    OntologyInvalidError,
    OntologyNameInvalidError,
    OntologyNotFoundError,
    OntologyStateInvalidError,
    ontology_service,
)
from ..services.ontology.access_context import OntologyAccessContext
from ..services.ontology.object_projection import (
    ObjectProjectionError,
    list_object_projection,
    read_object_projection,
    search_object_projection,
    search_objects_multi_projection,
)
from ..services.ontology.ontology_consistency import check_ontology_model_consistency as _run_consistency_check

logger = get_logger(__name__)

router = APIRouter(tags=["ChatData 本体管理（Admin）"], responses=JSON_API_RESPONSES)


def _error_response(e: Exception, fallback_msg: str, fallback_code: ErrorCode) -> JSONResponse:
    """本体业务异常 → 统一错误码映射。"""
    if isinstance(e, OntologyNameInvalidError):
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_ONTOLOGY_NAME_INVALID, status="error")
    if isinstance(e, OntologyInvalidError):
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_ONTOLOGY_INVALID, status="error")
    if isinstance(e, OntologyAlreadyExistsError):
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_ONTOLOGY_ALREADY_EXISTS, status="error")
    if isinstance(e, OntologyStateInvalidError):
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_ONTOLOGY_STATE_INVALID, status="error")
    if isinstance(e, OntologyNotFoundError):
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_ONTOLOGY_NOT_FOUND, status="error")
    if isinstance(e, ObjectProjectionError):
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_ONTOLOGY_INVALID, status="error")
    logger.error("%s: %s", fallback_msg, e, exc_info=True)
    return business_response(msg=fallback_msg, code=fallback_code, status="error")


def _ontology_route(fallback_msg: str, fallback_code: ErrorCode = ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED):
    """本体管理路由统一异常边界：仅保留业务语义，避免每个路由重复 try/except。"""

    def decorator(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except HTTPException:
                raise
            except Exception as e:  # noqa: BLE001 - 统一映射为业务错误响应并记录真实异常
                return _error_response(e, fallback_msg, fallback_code)

        return wrapper

    return decorator


@router.get("/admin/meta/ontology/ontologies")
@_ontology_route("获取本体列表失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def list_ontologies(request: Request) -> JSONResponse:
    _get_current_user(request)
    data = await ontology_service.list_ontologies_async()
    return business_response(data={"ontologies": data}, msg="获取成功")


@router.put("/admin/meta/ontology/ontologies/{ontology_name}")
@_ontology_route("保存本体失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def upsert_ontology(ontology_name: str, payload: OntologyUpsertRequest, request: Request) -> JSONResponse:
    current_user = _get_current_user(request)
    data = await ontology_service.upsert_ontology_async(
        ontology_name,
        payload.model_dump(),
        operator=str(current_user.user_id),
        operator_name=str(current_user.username or ""),
        allow_overwrite=payload.allow_overwrite,
    )
    return business_response(data=data, msg="保存成功")


@router.delete("/admin/meta/ontology/ontologies/{ontology_name}")
@_ontology_route("删除本体失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def delete_ontology(ontology_name: str, request: Request) -> JSONResponse:
    current_user = _get_current_user(request)
    await ontology_service.delete_ontology_async(
        ontology_name, operator=str(current_user.user_id), operator_name=str(current_user.username or "")
    )
    return business_response(data={"ontology_name": ontology_name}, msg="删除成功")


@router.get("/admin/meta/ontology/object-types")
@_ontology_route("获取本体对象类型列表失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def list_ontology_object_types(
    request: Request, keyword: str | None = None, status: str | None = None, ontology_id: int | None = None
) -> JSONResponse:
    _get_current_user(request)
    data = await ontology_service.list_object_types_async(keyword or "", status or "", ontology_id)
    return business_response(data={"object_types": data}, msg="获取成功")


@router.put("/admin/meta/ontology/object-types/{object_type_name}/source-binding")
@_ontology_route("保存对象数据源绑定失败", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def set_ontology_object_source_binding(
    object_type_name: str,
    payload: OntologySourceBindingRequest,
    request: Request,
    ontology_id: int | None = None,
) -> JSONResponse:
    current_user = _get_current_user(request)
    data = await ontology_service.set_source_binding_async(
        object_type_name,
        payload.model_dump(),
        ontology_id=ontology_id,
        operator=str(current_user.user_id or ""),
        operator_name=str(current_user.username or ""),
    )
    return business_response(data=data, msg="保存成功")


@router.get("/admin/meta/ontology/object-types/{object_type_name}")
@_ontology_route("获取本体对象类型详情失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def get_ontology_object_type(
    object_type_name: str, request: Request, ontology_id: int | None = None
) -> JSONResponse:
    _get_current_user(request)
    data = await ontology_service.get_object_type_async(
        object_type_name, ontology_id=ontology_id, include_property_dictionaries=True
    )
    if data is None:
        return business_response(
            msg=f"本体对象类型不存在: {object_type_name}", code=ErrorCode.CHATDATA_ONTOLOGY_NOT_FOUND, status="error"
        )
    return business_response(data=data, msg="获取成功")


@router.get("/admin/meta/ontology/object-types/{object_type_name}/objects")
async def list_ontology_objects(
    object_type_name: str,
    request: Request,
    keyword: str = "",
    limit: int = 20,
    offset: int = 0,
    semantic_config_id: str | None = None,
    ontology_id: int | None = None,
    member_datasource_ids: Annotated[list[str] | None, Query()] = None,
) -> JSONResponse:
    """对象实例分页列表（按标题键/主键搜索；只读投影）。"""
    try:
        current_user = _get_current_user(request)
        data = await list_object_projection(
            object_type_name,
            keyword=keyword,
            limit=max(1, min(limit, 100)),
            offset=max(0, offset),
            semantic_config_id=semantic_config_id,
            member_datasource_ids=member_datasource_ids or [],
            access=OntologyAccessContext(
                user_id=str(current_user.user_id or ""),
                username=str(current_user.username or ""),
                ontology_id=ontology_id,
            ),
        )
        return business_response(data=data, msg="获取成功")
    except HTTPException:
        raise
    except ObjectProjectionError as e:
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_ONTOLOGY_INVALID, status="error")
    except Exception as e:
        logger.error("读取本体对象列表失败: %s", e, exc_info=True)
        return business_response(
            msg="读取对象列表失败，请检查映射、数据源权限或稍后重试",
            code=ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED,
            status="error",
        )


@router.post("/admin/meta/ontology/object-types/{object_type_name}/objects/search")
async def search_ontology_objects(
    object_type_name: str,
    payload: OntologyObjectSearchRequest,
    request: Request,
) -> JSONResponse:
    """通用对象实例查询：关键词、属性过滤、排序、分页和总数（只读投影）。

    单 member 保持原 ``objects[]`` 契约；显式传多个 member 时走多机构统一
    ``results[]`` 契约（与指标层一致），逐机构并行查询。
    """
    try:
        current_user = _get_current_user(request)
        selected_members = [str(member).strip() for member in payload.member_datasource_ids if str(member).strip()]
        common_args: dict[str, Any] = {
            "keyword": payload.keyword,
            "filters": [item.model_dump() for item in payload.filters],
            "where": payload.where.model_dump() if payload.where else None,
            "sorts": [item.model_dump() for item in payload.sort],
            "limit": payload.limit,
            "offset": payload.offset,
            "semantic_config_id": payload.semantic_config_id,
            "include_derived_properties": payload.include_derived_properties,
            "access": OntologyAccessContext(
                user_id=str(current_user.user_id or ""),
                username=str(current_user.username or ""),
                ontology_id=payload.ontology_id,
            ),
        }
        if len(selected_members) > 1:
            data = await search_objects_multi_projection(
                object_type_name,
                member_datasource_ids=selected_members,
                **common_args,
            )
        else:
            data = await search_object_projection(
                object_type_name,
                member_datasource_ids=payload.member_datasource_ids,
                **common_args,
            )
        return business_response(data=data, msg="获取成功")
    except HTTPException:
        raise
    except ObjectProjectionError as e:
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_ONTOLOGY_INVALID, status="error")
    except Exception as e:
        logger.error("查询本体对象列表失败: %s", e, exc_info=True)
        return business_response(
            msg="查询对象列表失败，请检查映射、数据源权限或稍后重试",
            code=ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED,
            status="error",
        )


@router.get("/admin/meta/ontology/object-types/{object_type_name}/objects/read")
async def read_ontology_object(
    object_type_name: str,
    object_key: str,
    request: Request,
    semantic_config_id: str | None = None,
    ontology_id: int | None = None,
    member_datasource_ids: Annotated[list[str] | None, Query()] = None,
    member_datasource_id: Annotated[str | None, Query()] = None,
) -> JSONResponse:
    """按对象主键读取一个对象实例（数据库只读投影，不落对象存储）。"""
    try:
        current_user = _get_current_user(request)
        selected_members = member_datasource_ids or ([member_datasource_id] if member_datasource_id else [])
        data = await read_object_projection(
            object_type_name,
            object_key,
            semantic_config_id=semantic_config_id,
            member_datasource_ids=selected_members,
            access=OntologyAccessContext(
                user_id=str(current_user.user_id or ""),
                username=str(current_user.username or ""),
                ontology_id=ontology_id,
            ),
        )
        return business_response(data=data, msg="获取成功")
    except HTTPException:
        raise
    except ObjectProjectionError as e:
        return business_response(msg=str(e), code=ErrorCode.CHATDATA_ONTOLOGY_INVALID, status="error")
    except Exception as e:
        logger.error("读取本体对象失败: %s", e, exc_info=True)
        return business_response(
            msg="读取对象失败，请检查映射、数据源权限或稍后重试",
            code=ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED,
            status="error",
        )


@router.put("/admin/meta/ontology/object-types/{object_type_name}")
@_ontology_route("保存本体对象类型失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def upsert_ontology_object_type(
    object_type_name: str,
    payload: OntologyObjectTypeUpsertRequest,
    request: Request,
    ontology_id: int | None = None,
) -> JSONResponse:
    current_user = _get_current_user(request)
    body = payload.model_dump(exclude_unset=True)
    if ontology_id is not None and body.get("ontology_id") is None:
        body["ontology_id"] = ontology_id
    data = await ontology_service.upsert_object_type_async(
        object_type_name,
        body,
        operator=str(current_user.user_id),
        operator_name=str(current_user.username or ""),
        allow_overwrite=payload.allow_overwrite,
    )
    return business_response(data=data, msg="保存成功")


@router.delete("/admin/meta/ontology/object-types/{object_type_name}")
@_ontology_route("删除本体对象类型失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def delete_ontology_object_type(
    object_type_name: str, request: Request, ontology_id: int | None = None
) -> JSONResponse:
    current_user = _get_current_user(request)
    await ontology_service.delete_object_type_async(
        object_type_name,
        operator=str(current_user.user_id),
        operator_name=str(current_user.username or ""),
        ontology_id=ontology_id,
    )
    return business_response(data={"object_type_name": object_type_name}, msg="删除成功")


@router.post("/admin/meta/ontology/object-types/{object_type_name}/status")
@_ontology_route("本体对象类型状态变更失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def change_ontology_object_type_status(
    object_type_name: str,
    payload: OntologyObjectTypeStatusRequest,
    request: Request,
    ontology_id: int | None = None,
) -> JSONResponse:
    current_user = _get_current_user(request)
    data = await ontology_service.set_object_type_status_async(
        object_type_name,
        payload.status,
        payload.model_dump(),
        ontology_id=ontology_id,
        operator=str(current_user.user_id),
        operator_name=str(current_user.username or ""),
    )
    return business_response(data=data, msg="状态更新成功")


@router.post("/admin/meta/ontology/object-types/{object_type_name}/ontology")
@_ontology_route("对象类型本体归属变更失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def change_ontology_object_type_ontology(
    object_type_name: str,
    payload: OntologyObjectTypeOntologyRequest,
    request: Request,
    ontology_id: int | None = None,
) -> JSONResponse:
    current_user = _get_current_user(request)
    data = await ontology_service.set_object_type_ontology_async(
        object_type_name,
        payload.ontology_id,
        source_ontology_id=ontology_id,
        operator=str(current_user.user_id),
        operator_name=str(current_user.username or ""),
    )
    return business_response(data=data, msg="本体归属已更新")


@router.get("/admin/meta/ontology/relation-types")
@_ontology_route("获取本体关系类型列表失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def list_ontology_relations(
    request: Request,
    keyword: str | None = None,
    from_object_type: str | None = None,
    to_object_type: str | None = None,
    ontology_id: int | None = None,
) -> JSONResponse:
    _get_current_user(request)
    data = await ontology_service.list_relations_async(
        keyword or "", from_object_type or "", to_object_type or "", ontology_id=ontology_id
    )
    return business_response(data={"relation_types": data}, msg="获取成功")


@router.put("/admin/meta/ontology/relation-types/{relation_type_name}")
@_ontology_route("保存本体关系类型失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def upsert_ontology_relation(
    relation_type_name: str,
    payload: OntologyRelationTypeUpsertRequest,
    request: Request,
    ontology_id: int | None = None,
) -> JSONResponse:
    current_user = _get_current_user(request)
    body = payload.model_dump(exclude_unset=True)
    if ontology_id is not None and body.get("ontology_id") is None:
        body["ontology_id"] = ontology_id
    data = await ontology_service.upsert_relation_async(
        relation_type_name,
        body,
        operator=str(current_user.user_id),
        operator_name=str(current_user.username or ""),
        allow_overwrite=payload.allow_overwrite,
    )
    return business_response(data=data, msg="保存成功")


@router.delete("/admin/meta/ontology/relation-types/{relation_type_name}")
@_ontology_route("删除本体关系类型失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def delete_ontology_relation(
    relation_type_name: str, request: Request, ontology_id: int | None = None
) -> JSONResponse:
    current_user = _get_current_user(request)
    await ontology_service.delete_relation_async(
        relation_type_name,
        operator=str(current_user.user_id),
        operator_name=str(current_user.username or ""),
        ontology_id=ontology_id,
    )
    return business_response(data={"relation_type_name": relation_type_name}, msg="删除成功")


@router.post("/admin/meta/ontology/relation-types/{relation_type_name}/status")
@_ontology_route("本体关系类型状态变更失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
async def change_ontology_relation_status(
    relation_type_name: str,
    payload: OntologyRelationTypeStatusRequest,
    request: Request,
    ontology_id: int | None = None,
) -> JSONResponse:
    current_user = _get_current_user(request)
    data = await ontology_service.set_relation_status_async(
        relation_type_name,
        payload.status,
        operator=str(current_user.user_id),
        operator_name=str(current_user.username or ""),
        ontology_id=ontology_id,
    )
    return business_response(data=data, msg="状态更新成功")


def _filter_consistency_bundle(bundle: dict, ontology_id: int | None) -> dict:
    """把一致性巡检 bundle 收敛到单个本体；未指定本体时保持全局巡检。"""
    if ontology_id is None:
        return bundle
    object_types = [item for item in bundle.get("object_types") or [] if item.get("ontology_id") == ontology_id]
    object_type_ids = {int(item.get("id") or 0) for item in object_types}
    return {
        "object_types": object_types,
        "properties": [
            item for item in bundle.get("properties") or [] if int(item.get("object_type_id") or 0) in object_type_ids
        ],
        "relation_types": [
            item
            for item in bundle.get("relation_types") or []
            if int(item.get("from_object_type_id") or 0) in object_type_ids
            and int(item.get("to_object_type_id") or 0) in object_type_ids
        ],
        "mappings": [
            item for item in bundle.get("mappings") or [] if int(item.get("object_type_id") or 0) in object_type_ids
        ],
    }


async def _attach_source_metadata(bundle: dict) -> dict:
    """把对象绑定的数据源组、表/View 与物理列元数据补进巡检 bundle。"""
    object_type_ids = [int((item or {}).get("id") or 0) for item in bundle.get("object_types") or []]
    if not object_type_ids:
        return {**bundle, "mappings": []}
    bindings = await OntologyDao().list_source_bindings_async(object_type_ids)
    for binding in bindings:
        table = await get_group_table_async(
            str(binding.get("datasource_group_id") or ""),
            str(binding.get("physical_table") or ""),
        )
        if table is None:
            binding["physical_source_missing"] = True
            continue
        columns = {
            str(column.get("name") or ""): column
            for column in table.get("columns") or []
            if str(column.get("name") or "")
        }
        binding["physical_columns"] = columns
        binding["physical_column_types"] = {name: str(column.get("type") or "") for name, column in columns.items()}
        binding["resolved_source_kind"] = str(table.get("source_kind") or "")
    return {**bundle, "mappings": bindings}


def _severity_summary(findings: list[dict]) -> dict[str, int]:
    """findings 按 severity 计数（仅 error/warning/info 三档）。"""
    summary = {"error": 0, "warning": 0, "info": 0}
    for finding in findings:
        severity = str(finding.get("severity") or "")
        if severity in summary:
            summary[severity] += 1
    return summary


@router.get("/admin/meta/ontology/consistency-check")
async def check_ontology_model_consistency(request: Request, ontology_id: int | None = None) -> JSONResponse:
    """本体物理来源一致性健康巡检（管理端手动触发）。"""
    try:
        _get_current_user(request)
        bundle = await OntologyDao().load_injection_bundle_async()
        bundle = _filter_consistency_bundle(bundle, ontology_id)
        bundle = await _attach_source_metadata(bundle)
        findings = _run_consistency_check(bundle)
        summary = _severity_summary(findings)
        group_ids = {
            str(binding.get("datasource_group_id") or "")
            for binding in bundle.get("mappings") or []
            if str(binding.get("datasource_group_id") or "")
        }
        return business_response(
            data={
                "group_count": len(group_ids),
                "object_type_count": len(bundle.get("object_types") or []),
                "findings": findings,
                "summary": summary,
                "healthy": summary["error"] == 0 and summary["warning"] == 0,
            },
            msg="一致性检查完成",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("本体一致性检查失败: %s", e, exc_info=True)
        return _error_response(e, "本体一致性检查失败，请稍后重试", ErrorCode.CHATDATA_ONTOLOGY_OPERATION_FAILED)
