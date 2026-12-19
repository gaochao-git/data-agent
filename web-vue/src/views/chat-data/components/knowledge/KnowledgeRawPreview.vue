<script setup lang="ts">
/** 原始资料统一预览：raw 详情页与 Wiki 右栏「原文」Tab 共用。 */
import { computed, onBeforeUnmount, ref, watch, type PropType } from 'vue'
import type { KnowledgeRawItem } from '../../types/knowledge'
import { getKnowledgeRawFile, getKnowledgeRawOfficePreview } from '../../api/knowledge'
import DocumentPreviewBody from '../preview/DocumentPreviewBody.vue'
import { getPreviewFileKind } from '../../utils/filePreview'
import type { DocumentPreviewState } from '../../utils/documentPreview'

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
const previewState = computed<DocumentPreviewState>(() => {
  const fileName = rawPreview.value.fileName || props.raw?.filename || props.raw?.title || ''
  if (rawPreview.value.kind === 'empty') return { kind: 'empty', message: '选择文件后在这里查看原文。' }
  if (rawPreview.value.kind === 'pdf') return { ...rawPreview.value, url: pdfViewerSrc.value, fileName }
  return { ...rawPreview.value, fileName }
})
const previewClass = computed(() => {
  if (rawPreview.value.kind === 'pdf' || rawPreview.value.kind === 'office') return 'h-[70vh]'
  if (rawPreview.value.kind === 'text' || rawPreview.value.kind === 'image') return 'max-h-[70vh]'
  return ''
})
const previewTestId = computed(() => {
  if (rawPreview.value.kind === 'text') return 'knowledge-raw-text'
  if (rawPreview.value.kind === 'office') return 'knowledge-raw-office-preview'
  return undefined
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
  rawPreview.value = { kind: 'loading', message: '正在读取原文…' }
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
    <DocumentPreviewBody
      :state="previewState"
      :class="previewClass"
      :data-testid="previewTestId"
      :office-annotations-enabled="false"
      :office-hide-document-title="true"
      pdf-title="原始资料 PDF 预览"
    />
    <div v-if="rawPreview.truncated" class="mt-1 text-[10px] text-amber-600">{{ rawPreview.kind === 'office' ? '文档较大，预览内容已截断。' : '原文较大，仅显示前 512KB 内容。' }}</div>
  </div>
</template>
