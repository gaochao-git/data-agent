<script setup lang="ts">
/** 原始资料统一预览：raw 详情页与 Wiki 右栏「原文」Tab 共用。 */
import { computed, onBeforeUnmount, ref, watch, type PropType } from 'vue'
import type { KnowledgeRawItem } from '../../types/knowledge'
import { getKnowledgeRawFile, getKnowledgeRawOfficePreview } from '../../api/knowledge'
import OfficePreviewFrame from '../conversation/OfficePreviewFrame.vue'
import MarkdownFilePreview from '../conversation/MarkdownFilePreview.vue'
import { getPreviewFileKind } from '../../utils/filePreview'

type RawPreviewKind = 'empty' | 'loading' | 'text' | 'markdown' | 'image' | 'pdf' | 'office' | 'binary' | 'error'
interface RawPreviewState {
  kind: RawPreviewKind
  text?: string
  url?: string
  truncated?: boolean
  message?: string
  html?: string
  filePath?: string
  fileName?: string
}

const props = defineProps({
  raw: { type: Object as PropType<KnowledgeRawItem | null>, default: null },
  knowledgeBaseId: { type: String, default: '' },
})

const rawPreview = ref<RawPreviewState>({ kind: 'empty' })
let rawPreviewUrl: string | undefined
const PDF_VIEWER_PARAMS = 'navpanes=0&pagemode=none'
const pdfViewerSrc = computed(() => {
  const url = rawPreview.value.url || ''
  if (!url) return ''
  return `${url}${url.includes('#') ? '&' : '#'}${PDF_VIEWER_PARAMS}`
})

const clearRawPreview = () => {
  if (rawPreviewUrl) {
    URL.revokeObjectURL(rawPreviewUrl)
    rawPreviewUrl = undefined
  }
  rawPreview.value = { kind: 'empty' }
}

const isRawTextFile = (name: string, mimeType: string): boolean => {
  if (mimeType.startsWith('text/') || ['application/json', 'application/xml', 'application/javascript', 'application/x-yaml'].includes(mimeType)) return true
  return /\.(txt|md|markdown|json|xml|ya?ml|html?|css|js|ts|tsx|jsx|py|java|go|rs|c|cpp|h|sql|csv|log|sh|rb|php)$/i.test(name)
}

const loadRawPreview = async () => {
  clearRawPreview()
  const raw = props.raw
  if (!raw) return
  if (raw.content) {
    rawPreview.value = { kind: 'text', text: raw.content }
    return
  }
  if (!raw.filename) return
  rawPreview.value = { kind: 'loading' }
  const name = raw.filename || raw.title
  try {
    if (getPreviewFileKind(name) === 'office') {
      const response = await getKnowledgeRawOfficePreview(props.knowledgeBaseId, raw.id)
      if (props.raw?.id !== raw.id) return
      if (response.status !== 'success') throw new Error(response.msg || 'Office 预览失败')
      const preview = response.data
      if (!preview.available || !preview.html) {
        if (preview.reason === 'preview_too_large') throw new Error('文件过大，暂不支持 Office 预览')
        throw new Error('Office 预览暂不可用')
      }
      rawPreview.value = {
        kind: 'office', html: preview.html, filePath: raw.source_path || name, fileName: name, truncated: preview.truncated,
      }
      return
    }
    const blob = await getKnowledgeRawFile(props.knowledgeBaseId, raw.id)
    if (props.raw?.id !== raw.id) return
    const mimeType = blob.type || raw.mime_type || ''
    if (/\.(md|markdown)$/i.test(name)) {
      rawPreview.value = { kind: 'markdown', text: await blob.text() }
      return
    }
    if (isRawTextFile(name, mimeType)) {
      const limit = 512 * 1024
      const text = await (blob.size > limit ? blob.slice(0, limit) : blob).text()
      rawPreview.value = { kind: 'text', text, truncated: blob.size > limit }
      return
    }
    rawPreviewUrl = URL.createObjectURL(blob)
    if (mimeType.startsWith('image/')) {
      rawPreview.value = { kind: 'image', url: rawPreviewUrl }
    } else if (mimeType === 'application/pdf' || /\.pdf$/i.test(name)) {
      rawPreview.value = { kind: 'pdf', url: rawPreviewUrl }
    } else {
      rawPreview.value = { kind: 'binary', url: rawPreviewUrl, message: '该文件格式暂不支持在线预览，可下载原文件查看。' }
    }
  } catch (error) {
    if (props.raw?.id === raw.id) {
      rawPreview.value = { kind: 'error', message: error instanceof Error ? error.message : '读取原文失败' }
    }
  }
}

watch(() => [props.raw?.id, props.knowledgeBaseId], () => { void loadRawPreview() }, { immediate: true })
onBeforeUnmount(clearRawPreview)
</script>

<template>
  <div class="min-h-0 min-w-0" data-testid="knowledge-raw-preview">
    <div v-if="rawPreview.kind === 'loading'" class="rounded-lg bg-slate-50 px-3 py-8 text-center text-[12px] text-slate-400">正在读取原文…</div>
    <MarkdownFilePreview v-else-if="rawPreview.kind === 'markdown'" :content="rawPreview.text || ''" />
    <pre v-else-if="rawPreview.kind === 'text'" class="max-h-[70vh] overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-[12px] leading-6 text-slate-600" data-testid="knowledge-raw-text">{{ rawPreview.text }}</pre>
    <img v-else-if="rawPreview.kind === 'image'" :src="rawPreview.url" :alt="raw?.title || ''" class="max-h-[70vh] max-w-full rounded-lg border border-slate-200" />
    <iframe v-else-if="rawPreview.kind === 'pdf'" :src="pdfViewerSrc" class="h-[70vh] w-full rounded-lg border border-slate-200" title="原始资料 PDF 预览"></iframe>
    <OfficePreviewFrame v-else-if="rawPreview.kind === 'office'" data-testid="knowledge-raw-office-preview" class="h-[70vh]" :html="rawPreview.html || ''" :file-path="rawPreview.filePath || ''" :file-name="rawPreview.fileName || ''" :annotations-enabled="false" :hide-document-title="true" />
    <div v-else-if="rawPreview.kind === 'binary'" class="rounded-lg border border-dashed border-slate-200 bg-slate-50 p-4 text-[12px] text-slate-500">
      <div>{{ rawPreview.message }}</div>
      <a v-if="rawPreview.url" :href="rawPreview.url" :download="raw?.filename || raw?.title || ''" class="mt-2 inline-block text-sky-600 hover:underline">下载原文件</a>
    </div>
    <div v-else-if="rawPreview.kind === 'error'" class="rounded-lg bg-rose-50 p-4 text-[12px] text-rose-600">{{ rawPreview.message }}</div>
    <div v-else class="rounded-lg bg-slate-50 p-4 text-[12px] text-slate-400">选择文件后在这里查看原文。</div>
    <div v-if="rawPreview.truncated" class="mt-1 text-[10px] text-amber-600">{{ rawPreview.kind === 'office' ? '文档较大，预览内容已截断。' : '原文较大，仅显示前 512KB 内容。' }}</div>
  </div>
</template>
