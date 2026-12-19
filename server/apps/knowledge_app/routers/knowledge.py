"""知识管理路由：多个独立知识库的 raw 资料、Markdown Wiki、审核与派生图谱。"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from auth import get_current_user
from utils.error_codes import ErrorCode
from utils.logger import get_logger
from utils.response import JSON_API_RESPONSES, business_response

from ..services.knowledge_service import (
    KnowledgeBaseService,
    KnowledgeBusyError,
    KnowledgeNotFoundError,
    KnowledgeService,
    KnowledgeStoreError,
    KnowledgeValidationError,
)
from ..services.knowledge_wiki_compiler import WikiCompileError

logger = get_logger(__name__)
router = APIRouter(tags=["ChatData 知识管理"], responses=JSON_API_RESPONSES)
MAX_KNOWLEDGE_UPLOAD_BYTES = 50 * 1024 * 1024


class KnowledgeBaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)


class KnowledgeNameRename(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class KnowledgeWikiGroupRename(BaseModel):
    old_name: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=200)


class KnowledgeRawRename(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class KnowledgeRawDirectoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=2000)


class KnowledgeRawMove(BaseModel):
    parent: str = Field(default="", max_length=2000)


class KnowledgeRawDirectoryMove(BaseModel):
    path: str = Field(min_length=1, max_length=2000)
    parent: str = Field(default="", max_length=2000)


class KnowledgeRawDirectoryRename(BaseModel):
    path: str = Field(min_length=1, max_length=2000)
    name: str = Field(min_length=1, max_length=200)


class KnowledgeRawDirectoryDelete(BaseModel):
    path: str = Field(min_length=1, max_length=2000)


class KnowledgeWikiCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(default="", max_length=500_000)
    source_ids: list[str] = Field(default_factory=list)
    status: str = Field(default="draft", pattern="^(draft|reviewed)$")
    group: str = Field(default="", max_length=200)
    view_type: str = Field(default="knowledge", pattern="^(knowledge|mindmap)$")


class KnowledgeWikiMove(BaseModel):
    group: str = Field(default="", max_length=200)


class KnowledgeWikiDirectoryMove(BaseModel):
    path: str = Field(min_length=1, max_length=200)
    parent: str = Field(default="", max_length=200)


class KnowledgeWikiDirectoryExtract(BaseModel):
    group: str = Field(min_length=1, max_length=200)
    instruction: str = Field(min_length=1, max_length=2000)


class KnowledgeWikiCompile(BaseModel):
    raw_id: str = Field(min_length=1, max_length=80)


class KnowledgeViewGenerate(BaseModel):
    instruction: str = Field(min_length=1, max_length=2000)
    kind: str | None = Field(default=None, pattern="^(mindmap|knowledge|er|architecture|workflow|html)$")


class KnowledgeWikiUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, max_length=500_000)
    source_ids: list[str] | None = None
    status: str | None = Field(default=None, pattern="^(draft|reviewed)$")
    view_type: str | None = Field(default=None, pattern="^(knowledge|mindmap)$")


def _actor_name(request: Request) -> str:
    return str(get_current_user(request).username or "")


def _service(knowledge_base_id: str) -> KnowledgeService:
    KnowledgeBaseService().get_base(knowledge_base_id)
    return KnowledgeService(knowledge_base_id)


@router.get("/knowledge/bases")
async def list_knowledge_bases() -> JSONResponse:
    return business_response(data={"bases": KnowledgeBaseService().list_bases()}, msg="获取知识库列表成功")


@router.post("/knowledge/bases")
async def create_knowledge_base(payload: KnowledgeBaseCreate, request: Request) -> JSONResponse:
    user = get_current_user(request)
    try:
        base = KnowledgeBaseService().create_base(
            name=payload.name, description=payload.description, created_by=str(user.username or "")
        )
        return business_response(data=base, msg="知识库已创建")
    except Exception as exc:
        return _error(exc, "创建知识库")


@router.patch("/knowledge/bases/{base_id}")
async def rename_knowledge_base(base_id: str, payload: KnowledgeNameRename) -> JSONResponse:
    try:
        return business_response(data=KnowledgeBaseService().rename_base(base_id, payload.name), msg="知识库已重命名")
    except Exception as exc:
        return _error(exc, "重命名知识库")


@router.delete("/knowledge/bases/{base_id}")
async def delete_knowledge_base(base_id: str) -> JSONResponse:
    try:
        KnowledgeBaseService().delete_base(base_id)
        return business_response(data={"id": base_id}, msg="知识库已删除")
    except Exception as exc:
        return _error(exc, "删除知识库")


def _error(exc: Exception, action: str) -> JSONResponse:
    if isinstance(exc, KnowledgeNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, KnowledgeBusyError):
        return business_response(msg=str(exc), code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")
    if isinstance(exc, KnowledgeValidationError):
        return business_response(msg=str(exc), code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")
    if isinstance(exc, KnowledgeStoreError):
        logger.error("知识管理%s失败: %s", action, exc, exc_info=True)
        return business_response(
            msg=f"知识管理{action}失败，请稍后重试",
            code=ErrorCode.CHATDATA_GENERIC_OPERATION_FAILED,
            status="error",
        )
    raise exc


@router.get("/knowledge/concept-graph")
async def get_knowledge_concept_graph(knowledge_base_id: str = Query(...)) -> JSONResponse:
    try:
        return business_response(data=_service(knowledge_base_id).graphify_concept_graph(), msg="获取概念图成功")
    except Exception as exc:
        return _error(exc, "读取概念图")


@router.get("/knowledge/generation-status")
async def get_knowledge_generation_status(knowledge_base_id: str = Query(...)) -> JSONResponse:
    try:
        return business_response(data=_service(knowledge_base_id).generation_progress(), msg="获取生成状态成功")
    except Exception as exc:
        return _error(exc, "读取生成状态")


@router.get("/knowledge/state")
async def get_knowledge_state(request: Request, knowledge_base_id: str = Query(...)) -> JSONResponse:
    try:
        return business_response(data=(_service(knowledge_base_id)).get_state(), msg="获取知识库成功")
    except Exception as exc:
        return _error(exc, "读取")


@router.patch("/knowledge/raw/{raw_id}")
async def rename_knowledge_raw(
    raw_id: str, payload: KnowledgeRawRename, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        record = _service(knowledge_base_id).rename_raw(raw_id, payload.title)
        return business_response(data=record, msg="原始资料已重命名")
    except Exception as exc:
        return _error(exc, "重命名原始资料")


@router.delete("/knowledge/raw/{raw_id}")
async def delete_knowledge_raw(raw_id: str, knowledge_base_id: str = Query(...)) -> JSONResponse:
    try:
        _service(knowledge_base_id).delete_raw(raw_id)
        return business_response(data={"id": raw_id}, msg="原始资料已删除")
    except Exception as exc:
        return _error(exc, "删除原始资料")


@router.post("/knowledge/raw/directories/rename")
async def rename_knowledge_raw_directory(
    payload: KnowledgeRawDirectoryRename, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        result = _service(knowledge_base_id).rename_raw_directory(payload.path, payload.name)
        return business_response(data=result, msg="原始资料目录已重命名")
    except Exception as exc:
        return _error(exc, "重命名原始资料目录")


@router.post("/knowledge/raw/directories/delete")
async def delete_knowledge_raw_directory(
    payload: KnowledgeRawDirectoryDelete, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        result = _service(knowledge_base_id).delete_raw_directory(payload.path)
        return business_response(data=result, msg="原始资料目录已删除")
    except Exception as exc:
        return _error(exc, "删除原始资料目录")


@router.post("/knowledge/raw/directories")
async def create_knowledge_raw_directory(
    payload: KnowledgeRawDirectoryCreate, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        result = _service(knowledge_base_id).create_raw_directory(payload.name)
        return business_response(data=result, msg="原始资料目录已创建")
    except Exception as exc:
        return _error(exc, "创建原始资料目录")


@router.post("/knowledge/raw/directories/move")
async def move_knowledge_raw_directory(
    payload: KnowledgeRawDirectoryMove, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        result = _service(knowledge_base_id).move_raw_directory(payload.path, payload.parent)
        return business_response(data=result, msg="原始资料目录已移动")
    except Exception as exc:
        return _error(exc, "移动原始资料目录")


@router.post("/knowledge/raw/{raw_id}/move")
async def move_knowledge_raw(
    raw_id: str, payload: KnowledgeRawMove, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        record = _service(knowledge_base_id).move_raw(raw_id, payload.parent)
        return business_response(data=record, msg="原始资料已移动")
    except Exception as exc:
        return _error(exc, "移动原始资料")


@router.post("/knowledge/raw/upload")
async def upload_knowledge_raw(
    request: Request,
    knowledge_base_id: str = Query(...),
    file: UploadFile = File(...),
    relative_path: str = Form(""),
) -> JSONResponse:
    filename = Path(file.filename or "").name.strip()
    if not filename:
        return business_response(msg="文件名不能为空", code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")
    content = await file.read(MAX_KNOWLEDGE_UPLOAD_BYTES + 1)
    if len(content) > MAX_KNOWLEDGE_UPLOAD_BYTES:
        return business_response(msg="文件不能超过 50MB", code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")
    try:
        record = (_service(knowledge_base_id)).create_raw_from_file(
            filename=filename,
            mime_type=str(file.content_type or ""),
            content=content,
            relative_path=relative_path,
            created_by=_actor_name(request),
        )
        return business_response(data=record, msg="资料文件已上传")
    except Exception as exc:
        return _error(exc, "上传资料")


@router.get("/knowledge/raw/{raw_id}/office-preview")
async def get_knowledge_raw_office_preview(raw_id: str, knowledge_base_id: str = Query(...)) -> JSONResponse:
    try:
        data = await _service(knowledge_base_id).raw_office_preview(raw_id)
        return business_response(data=data, msg="获取成功")
    except Exception as exc:
        return _error(exc, "读取 Office 预览")


@router.get("/knowledge/raw/{raw_id}/file")
async def get_knowledge_raw_file(raw_id: str, request: Request, knowledge_base_id: str = Query(...)) -> Response:
    try:
        path, mime_type = _service(knowledge_base_id).raw_file(raw_id)
        return FileResponse(path, media_type=mime_type)
    except Exception as exc:
        return _error(exc, "读取原始文件")


@router.post("/knowledge/wiki")
async def create_knowledge_wiki(
    payload: KnowledgeWikiCreate, request: Request, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        record = (_service(knowledge_base_id)).create_wiki(**payload.model_dump(), created_by=_actor_name(request))
        return business_response(data=record, msg="Wiki 页面已创建")
    except Exception as exc:
        return _error(exc, "保存 Wiki")


@router.put("/knowledge/wiki/{wiki_id}")
async def update_knowledge_wiki(
    wiki_id: str, payload: KnowledgeWikiUpdate, request: Request, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        record = (_service(knowledge_base_id)).update_wiki(wiki_id, **payload.model_dump())
        return business_response(data=record, msg="Wiki 页面已更新")
    except Exception as exc:
        return _error(exc, "更新 Wiki")


@router.post("/knowledge/wiki/{wiki_id}/views/generate")
async def generate_knowledge_view(
    wiki_id: str, payload: KnowledgeViewGenerate, request: Request, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        record = await _service(knowledge_base_id).generate_view(
            wiki_id, payload.instruction, kind=payload.kind, created_by=_actor_name(request)
        )
        return business_response(data=record, msg=f"已生成视图：{record['title']}")
    except Exception as exc:
        return _error(exc, "生成视图")


@router.get("/knowledge/wiki/{wiki_id}/views/{view_id}/archify-html")
async def get_knowledge_view_archify_html(
    wiki_id: str, view_id: str, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        data = await _service(knowledge_base_id).render_view_archify_html(wiki_id, view_id)
        return business_response(data=data, msg="Archify 图已生成")
    except Exception as exc:
        return _error(exc, "渲染 ER 图")


@router.post("/knowledge/wiki/{wiki_id}/review")
async def review_knowledge_wiki(wiki_id: str, request: Request, knowledge_base_id: str = Query(...)) -> JSONResponse:
    try:
        record = (_service(knowledge_base_id)).review_wiki(wiki_id)
        return business_response(data=record, msg="Wiki 页面已审核通过")
    except Exception as exc:
        return _error(exc, "审核 Wiki")


@router.post("/knowledge/wiki/{wiki_id}/apply-generated")
async def apply_generated_wiki(wiki_id: str, request: Request, knowledge_base_id: str = Query(...)) -> JSONResponse:
    try:
        record = (_service(knowledge_base_id)).apply_generated_update(wiki_id)
        return business_response(data=record, msg="已应用最新生成版本，请重新审核")
    except Exception as exc:
        return _error(exc, "应用生成更新")


@router.delete("/knowledge/wiki/{wiki_id}")
async def delete_knowledge_wiki(wiki_id: str, knowledge_base_id: str = Query(...)) -> JSONResponse:
    try:
        _service(knowledge_base_id).delete_wiki(wiki_id)
        return business_response(data={"id": wiki_id}, msg="Wiki 页面已删除")
    except Exception as exc:
        return _error(exc, "删除 Wiki")


@router.post("/knowledge/wiki/groups/rename")
async def rename_knowledge_wiki_group(
    payload: KnowledgeWikiGroupRename, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        result = _service(knowledge_base_id).rename_wiki_group(payload.old_name, payload.name)
        return business_response(data=result, msg="Wiki 主题已重命名")
    except Exception as exc:
        return _error(exc, "重命名 Wiki 主题")


@router.post("/knowledge/wiki/groups/delete")
async def delete_knowledge_wiki_group(
    payload: KnowledgeNameRename, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        result = _service(knowledge_base_id).delete_wiki_group(payload.name)
        return business_response(data=result, msg="Wiki 主题已删除")
    except Exception as exc:
        return _error(exc, "删除 Wiki 主题")


@router.post("/knowledge/wiki/directories")
async def create_knowledge_wiki_directory(
    payload: KnowledgeNameRename, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        result = _service(knowledge_base_id).create_wiki_directory(payload.name)
        return business_response(data=result, msg="Wiki 目录已创建")
    except Exception as exc:
        return _error(exc, "创建 Wiki 目录")


@router.post("/knowledge/wiki/directories/extract")
async def extract_knowledge_wiki_directory(
    payload: KnowledgeWikiDirectoryExtract, request: Request, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        result = await _service(knowledge_base_id).extract_wiki_directory(
            payload.group, payload.instruction, created_by=_actor_name(request)
        )
        return business_response(data=result, msg=f"已抽取 {result['created']} 篇 Wiki 草稿")
    except WikiCompileError as exc:
        return business_response(msg=str(exc), code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")
    except Exception as exc:
        return _error(exc, "按场景抽取 Wiki")


@router.post("/knowledge/wiki/directories/move")
async def move_knowledge_wiki_directory(
    payload: KnowledgeWikiDirectoryMove, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        result = _service(knowledge_base_id).move_wiki_group(payload.path, payload.parent)
        return business_response(data=result, msg="Wiki 文件夹已移动")
    except Exception as exc:
        return _error(exc, "移动 Wiki 文件夹")


@router.post("/knowledge/wiki/{wiki_id}/move")
async def move_knowledge_wiki(
    wiki_id: str, payload: KnowledgeWikiMove, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        record = _service(knowledge_base_id).move_wiki(wiki_id, payload.group)
        return business_response(data=record, msg="Wiki 已移动")
    except Exception as exc:
        return _error(exc, "移动 Wiki")


@router.post("/knowledge/wiki/extract-flow-relations")
async def extract_knowledge_flow_relations(request: Request, knowledge_base_id: str = Query(...)) -> JSONResponse:
    try:
        result = await _service(knowledge_base_id).extract_flow_relations()
        return business_response(data=result, msg=f"已抽取 {result['created']} 条流程关系")
    except WikiCompileError as exc:
        return business_response(msg=str(exc), code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")
    except Exception as exc:
        return _error(exc, "抽取流程关系")


@router.post("/knowledge/wiki/compile")
async def compile_knowledge_wiki(
    payload: KnowledgeWikiCompile, request: Request, knowledge_base_id: str = Query(...)
) -> JSONResponse:
    try:
        result = await _service(knowledge_base_id).compile_wiki_from_raw(payload.raw_id, _actor_name(request))
        return business_response(data=result, msg=f"LLM Wiki 已编译 {result['created']} 篇草稿")
    except WikiCompileError as exc:
        return business_response(msg=str(exc), code=ErrorCode.CHATDATA_BAD_REQUEST, status="error")
    except Exception as exc:
        return _error(exc, "编译 Wiki")


@router.post("/knowledge/wiki/generate")
async def generate_knowledge_wiki(request: Request, knowledge_base_id: str = Query(...)) -> JSONResponse:
    try:
        service = _service(knowledge_base_id)
        result = await asyncio.to_thread(service.generate_wiki, _actor_name(request))
        return business_response(data=result, msg="Graphify 已生成 Wiki")
    except Exception as exc:
        return _error(exc, "生成 Wiki")
