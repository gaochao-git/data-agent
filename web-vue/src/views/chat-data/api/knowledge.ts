/** 知识管理 API：raw 资料、Wiki 页面和派生图谱。 */
import request from '@/utils/request'
import type { ApiResponse } from '../types/shared'
import type { KnowledgeBase, KnowledgeConceptGraph, KnowledgeFlowExtractionResult, KnowledgeGenerationProgress, KnowledgeRawItem, KnowledgeRawOfficePreview, KnowledgeState, KnowledgeViewRecord, KnowledgeWikiCompileResult, KnowledgeWikiItem, KnowledgeWikiViewType, KnowledgeViewKind } from '../types/knowledge'

import { CHATDATA_API_PREFIX } from './constants'

const KNOWLEDGE_API_PREFIX = `${CHATDATA_API_PREFIX}/knowledge`

export function getKnowledgeState(projectId: string): Promise<ApiResponse<KnowledgeState>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/state`, method: 'get', params: { knowledge_base_id: projectId } })
}

export function uploadKnowledgeRaw(projectId: string, file: File, relativePath = file.name): Promise<ApiResponse<KnowledgeRawItem>> {
  const data = new FormData()
  data.append('file', file)
  data.append('relative_path', relativePath)
  return request({
    url: `${KNOWLEDGE_API_PREFIX}/raw/upload`,
    method: 'post',
    data,
    params: { knowledge_base_id: projectId },
    headers: { 'Content-Type': 'multipart/form-data' },
  })
}

export function getKnowledgeRawFile(knowledgeBaseId: string, rawId: string): Promise<Blob> {
  return request({
    url: `${KNOWLEDGE_API_PREFIX}/raw/${rawId}/file`,
    method: 'get',
    params: { knowledge_base_id: knowledgeBaseId },
    responseType: 'blob',
  }) as unknown as Promise<Blob>
}

export function createKnowledgeWiki(projectId: string, data: {
  title: string
  content: string
  source_ids: string[]
  status?: 'draft' | 'reviewed'
  group?: string
  view_type?: KnowledgeWikiViewType
}): Promise<ApiResponse<KnowledgeWikiItem>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki`, method: 'post', data, params: { knowledge_base_id: projectId } })
}

export function updateKnowledgeWiki(projectId: string, wikiId: string, data: {
  title?: string
  content?: string
  source_ids?: string[]
  status?: 'draft' | 'reviewed'
  view_type?: KnowledgeWikiViewType
}): Promise<ApiResponse<KnowledgeWikiItem>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/${wikiId}`, method: 'put', data, params: { knowledge_base_id: projectId } })
}

export function reviewKnowledgeWiki(projectId: string, wikiId: string): Promise<ApiResponse<KnowledgeWikiItem>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/${wikiId}/review`, method: 'post', params: { knowledge_base_id: projectId }, timeout: 900000 })
}

export interface KnowledgeGenerateResult {
  generated: number
  created?: number
  updated?: number
  unchanged?: number
  skipped?: number
  state: KnowledgeState
}

export function generateKnowledgeWiki(knowledgeBaseId: string): Promise<ApiResponse<KnowledgeGenerateResult>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/generate`, method: 'post', params: { knowledge_base_id: knowledgeBaseId }, timeout: 900000 })
}

export function applyGeneratedWiki(knowledgeBaseId: string, wikiId: string): Promise<ApiResponse<KnowledgeWikiItem>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/${wikiId}/apply-generated`, method: 'post', params: { knowledge_base_id: knowledgeBaseId } })
}

export function listKnowledgeBases(): Promise<ApiResponse<{ bases: KnowledgeBase[] }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/bases`, method: 'get' })
}

export function createKnowledgeBase(data: { name: string; description?: string }): Promise<ApiResponse<KnowledgeBase>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/bases`, method: 'post', data })
}

export function renameKnowledgeBase(knowledgeBaseId: string, name: string): Promise<ApiResponse<KnowledgeBase>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/bases/${knowledgeBaseId}`, method: 'patch', data: { name } })
}

export function deleteKnowledgeBase(knowledgeBaseId: string): Promise<ApiResponse<{ id: string }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/bases/${knowledgeBaseId}`, method: 'delete' })
}

export function renameKnowledgeRaw(knowledgeBaseId: string, rawId: string, title: string): Promise<ApiResponse<KnowledgeRawItem>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/raw/${rawId}`, method: 'patch', data: { title }, params: { knowledge_base_id: knowledgeBaseId } })
}

export function deleteKnowledgeRaw(knowledgeBaseId: string, rawId: string): Promise<ApiResponse<{ id: string }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/raw/${rawId}`, method: 'delete', params: { knowledge_base_id: knowledgeBaseId } })
}

export function renameKnowledgeRawDirectory(knowledgeBaseId: string, path: string, name: string): Promise<ApiResponse<{ path: string; renamed: number }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/raw/directories/rename`, method: 'post', data: { path, name }, params: { knowledge_base_id: knowledgeBaseId } })
}

export function deleteKnowledgeRawDirectory(knowledgeBaseId: string, path: string): Promise<ApiResponse<{ path: string; deleted: number }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/raw/directories/delete`, method: 'post', data: { path }, params: { knowledge_base_id: knowledgeBaseId } })
}

export function createKnowledgeRawDirectory(knowledgeBaseId: string, name: string): Promise<ApiResponse<{ path: string }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/raw/directories`, method: 'post', data: { name }, params: { knowledge_base_id: knowledgeBaseId } })
}

export function moveKnowledgeRaw(knowledgeBaseId: string, rawId: string, parent: string): Promise<ApiResponse<KnowledgeRawItem>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/raw/${rawId}/move`, method: 'post', data: { parent }, params: { knowledge_base_id: knowledgeBaseId } })
}

export function moveKnowledgeRawDirectory(knowledgeBaseId: string, path: string, parent: string): Promise<ApiResponse<{ path: string; moved: number }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/raw/directories/move`, method: 'post', data: { path, parent }, params: { knowledge_base_id: knowledgeBaseId } })
}

export function deleteKnowledgeWiki(knowledgeBaseId: string, wikiId: string): Promise<ApiResponse<{ id: string }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/${wikiId}`, method: 'delete', params: { knowledge_base_id: knowledgeBaseId } })
}

export function renameKnowledgeWikiGroup(knowledgeBaseId: string, oldName: string, name: string): Promise<ApiResponse<{ name: string; updated: number }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/groups/rename`, method: 'post', data: { old_name: oldName, name }, params: { knowledge_base_id: knowledgeBaseId } })
}

export function deleteKnowledgeWikiGroup(knowledgeBaseId: string, name: string): Promise<ApiResponse<{ name: string; deleted: number }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/groups/delete`, method: 'post', data: { name }, params: { knowledge_base_id: knowledgeBaseId } })
}

export function createKnowledgeWikiDirectory(knowledgeBaseId: string, name: string): Promise<ApiResponse<{ name: string }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/directories`, method: 'post', data: { name }, params: { knowledge_base_id: knowledgeBaseId } })
}

export interface KnowledgeWikiDirectoryExtractResult {
  created: number
  pages: Array<{ id: string; title: string }>
  selected_source_ids: string[]
  warnings: string[]
  state: KnowledgeState
}

export function extractKnowledgeWikiDirectory(
  knowledgeBaseId: string,
  group: string,
  instruction: string,
): Promise<ApiResponse<KnowledgeWikiDirectoryExtractResult>> {
  return request({
    url: `${KNOWLEDGE_API_PREFIX}/wiki/directories/extract`,
    method: 'post',
    data: { group, instruction },
    params: { knowledge_base_id: knowledgeBaseId },
    timeout: 900000,
  })
}

export function moveKnowledgeWiki(knowledgeBaseId: string, wikiId: string, group: string): Promise<ApiResponse<KnowledgeWikiItem>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/${wikiId}/move`, method: 'post', data: { group }, params: { knowledge_base_id: knowledgeBaseId } })
}

export function moveKnowledgeWikiGroup(knowledgeBaseId: string, path: string, parent: string): Promise<ApiResponse<{ name: string; updated: number }>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/directories/move`, method: 'post', data: { path, parent }, params: { knowledge_base_id: knowledgeBaseId } })
}

export function getKnowledgeGenerationProgress(knowledgeBaseId: string): Promise<ApiResponse<KnowledgeGenerationProgress>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/generation-status`, method: 'get', params: { knowledge_base_id: knowledgeBaseId } })
}

export function getKnowledgeConceptGraph(knowledgeBaseId: string): Promise<ApiResponse<KnowledgeConceptGraph>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/concept-graph`, method: 'get', params: { knowledge_base_id: knowledgeBaseId } })
}

export function compileKnowledgeWiki(knowledgeBaseId: string, rawId: string): Promise<ApiResponse<KnowledgeWikiCompileResult>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/compile`, method: 'post', data: { raw_id: rawId }, params: { knowledge_base_id: knowledgeBaseId }, timeout: 900000 })
}

export function extractKnowledgeFlowRelations(knowledgeBaseId: string): Promise<ApiResponse<KnowledgeFlowExtractionResult>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki/extract-flow-relations`, method: 'post', params: { knowledge_base_id: knowledgeBaseId }, timeout: 900000 })
}

export function renderKnowledgeViewArchifyHtml(knowledgeBaseId: string, wikiId: string, viewId: string): Promise<ApiResponse<{ view_id: string; html: string }>> {
  return request({
    url: `${KNOWLEDGE_API_PREFIX}/wiki/${wikiId}/views/${viewId}/archify-html`,
    method: 'get',
    params: { knowledge_base_id: knowledgeBaseId },
    timeout: 180000,
  })
}

export function generateKnowledgeView(
  knowledgeBaseId: string,
  wikiId: string,
  instruction: string,
  kind?: KnowledgeViewKind,
): Promise<ApiResponse<KnowledgeViewRecord>> {
  return request({
    url: `${KNOWLEDGE_API_PREFIX}/wiki/${wikiId}/views/generate`,
    method: 'post',
    data: { instruction, ...(kind ? { kind } : {}) },
    params: { knowledge_base_id: knowledgeBaseId },
    timeout: 900000,
  })
}

export function getKnowledgeRawOfficePreview(
  knowledgeBaseId: string,
  rawId: string,
): Promise<ApiResponse<KnowledgeRawOfficePreview>> {
  return request({
    url: `${KNOWLEDGE_API_PREFIX}/raw/${rawId}/office-preview`,
    method: 'get',
    params: { knowledge_base_id: knowledgeBaseId },
    timeout: 300000,
  })
}
