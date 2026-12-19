/** 知识管理 API：raw 资料、Wiki 页面和派生图谱。 */
import request from '@/utils/request'
import type { ApiResponse } from '../types/shared'
import type { KnowledgeBase, KnowledgeConceptGraph, KnowledgeGenerationProgress, KnowledgeRawItem, KnowledgeState, KnowledgeWikiItem } from '../types/knowledge'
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
}): Promise<ApiResponse<KnowledgeWikiItem>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/wiki`, method: 'post', data, params: { knowledge_base_id: projectId } })
}

export function updateKnowledgeWiki(projectId: string, wikiId: string, data: {
  title?: string
  content?: string
  source_ids?: string[]
  status?: 'draft' | 'reviewed'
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

export function getKnowledgeGenerationProgress(knowledgeBaseId: string): Promise<ApiResponse<KnowledgeGenerationProgress>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/generation-status`, method: 'get', params: { knowledge_base_id: knowledgeBaseId } })
}

export function getKnowledgeConceptGraph(knowledgeBaseId: string): Promise<ApiResponse<KnowledgeConceptGraph>> {
  return request({ url: `${KNOWLEDGE_API_PREFIX}/concept-graph`, method: 'get', params: { knowledge_base_id: knowledgeBaseId } })
}
