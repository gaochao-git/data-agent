<script setup lang="ts">
/** 统一文档预览展示：只根据标准化 state 渲染，不负责上传、权限和读取。 */
import { type PropType } from 'vue'
import type { DocumentPreviewState } from '../../utils/documentPreview'
import OfficePreviewFrame from '../conversation/OfficePreviewFrame.vue'
import MarkdownFilePreview from '../conversation/MarkdownFilePreview.vue'
import CodeFilePreview from '../conversation/CodeFilePreview.vue'
import HtmlPagePreview from '../conversation/HtmlPagePreview.vue'
import MermaidFilePreview from '../conversation/MermaidFilePreview.vue'

const props = defineProps({
  state: { type: Object as PropType<DocumentPreviewState>, required: true },
  officeAnnotationsEnabled: { type: Boolean, default: false },
  officeDraftText: { type: String, default: '' },
  officeFullscreen: { type: Boolean, default: false },
  officeHideDocumentTitle: { type: Boolean, default: false },
  pdfTitle: { type: String, default: 'PDF 预览' },
})
const emit = defineEmits(['office-add', 'update:officeDraftText'])
</script>

<template>
  <div class="flex min-h-0 min-w-0 flex-1 flex-col">
    <div v-if="state.kind === 'loading'" class="flex flex-1 items-center justify-center rounded-lg bg-slate-50 px-3 py-8 text-center text-xs text-slate-400">
      {{ state.message || '文件加载中...' }}
    </div>
    <div v-else-if="state.kind === 'error'" class="rounded-lg bg-rose-50 p-4 text-xs text-rose-600">
      {{ state.message || '文件加载失败' }}
    </div>
    <OfficePreviewFrame
      v-else-if="state.kind === 'office'"
      data-testid="document-preview-office"
      :html="state.html || ''"
      :file-path="state.filePath || ''"
      :file-name="state.fileName || state.filePath || ''"
      :annotations-enabled="officeAnnotationsEnabled"
      :hide-document-title="officeHideDocumentTitle"
      :draft-text="officeDraftText"
      :fullscreen="officeFullscreen"
      @add="emit('office-add', $event)"
      @update:draft-text="emit('update:officeDraftText', $event)"
    />
    <div v-else-if="state.kind === 'markdown'" class="flex min-h-0 flex-1 flex-col">
      <MarkdownFilePreview :content="state.text || ''" class="min-h-0 flex-1" />
    </div>
    <div v-else-if="state.kind === 'code'" class="flex min-h-0 flex-1 flex-col">
      <CodeFilePreview :content="state.text || ''" :language="state.language || 'yaml'" class="min-h-0 flex-1" />
    </div>
    <HtmlPagePreview v-else-if="state.kind === 'html'" :html="state.html || ''" class="min-h-0 flex-1" />
    <MermaidFilePreview v-else-if="state.kind === 'mermaid'" :content="state.text || ''" class="min-h-0 flex-1" />
    <div v-else-if="state.kind === 'image'" class="flex min-h-0 flex-1 items-center justify-center overflow-auto p-2">
      <img :src="state.url || ''" :alt="state.fileName || state.filePath || ''" class="max-h-full max-w-full object-contain" />
    </div>
    <iframe
      v-else-if="state.kind === 'pdf'"
      :src="state.url || ''"
      class="min-h-0 w-full flex-1 border-0 bg-white"
      :title="pdfTitle"
    ></iframe>
    <div v-else-if="state.kind === 'binary'" class="rounded-lg border border-dashed border-slate-200 bg-slate-50 p-4 text-xs text-slate-500">
      <div>{{ state.message || '该文件格式暂不支持在线预览，可下载原文件查看。' }}</div>
      <a v-if="state.url" :href="state.url" :download="state.fileName || ''" class="mt-2 inline-block text-sky-600 hover:underline">下载原文件</a>
    </div>
    <pre v-else-if="state.kind === 'text'" class="m-0 min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-xs leading-6 text-slate-600">{{ state.text || '' }}</pre>
    <div v-else class="flex min-h-[120px] flex-1 items-center justify-center rounded-lg bg-slate-50 px-3 py-8 text-center text-xs text-slate-400">
      {{ state.message || '暂无可预览内容。' }}
    </div>
  </div>
</template>
