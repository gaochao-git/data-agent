<script setup lang="ts">
/**
 * 用户消息：划选引用 chip、@ 工作区文件 chip、附件卡片、正文气泡与时间戳。
 * 数据派生统一走 utils/messageView（与历史回放同口径）。
 */
import type { PropType } from 'vue'
import { computed } from 'vue'
import { ElPopover } from 'element-plus'
import type { Message, MessageAttachment } from '../../../types'
import {
  formatFileSize,
  getEffectiveAttachments,
  getUserMentionedFiles,
  getUserQuotedSnippets,
  getUserDocumentAnnotations,
  isLongUserMessage,
  stripAttachmentPlaceholders,
  stripUserMessageInternalSuffixes,
  USER_MESSAGE_SCROLL_MAX_HEIGHT,
} from '../../../utils/messageView'
import { fileIconNameByExtension } from '../../../utils/fileTypeIcon'
import { formatDateTimeValue } from '../../../utils'
import { copyTextToClipboard } from '../../../utils/clipboard'

const props = defineProps({
  message: { type: Object as PropType<Message>, required: true },
})

const emit = defineEmits<{
  openAttachment: [attachment: MessageAttachment]
}>()

const quotedSnippets = computed(() => getUserQuotedSnippets(props.message))
const documentAnnotations = computed(() => getUserDocumentAnnotations(props.message))
const mentionedFiles = computed(() => getUserMentionedFiles(props.message))
const attachments = computed(() => getEffectiveAttachments(props.message))
const displayContent = computed(() => (
  stripAttachmentPlaceholders(stripUserMessageInternalSuffixes(props.message.content))
))
const copyText = computed(() => displayContent.value.trim())
const longMessage = computed(() => isLongUserMessage(displayContent.value))

const handleAttachmentClick = (attachment: MessageAttachment) => {
  emit('openAttachment', attachment)
}

const handleCopy = async () => {
  if (!copyText.value) return
  await copyTextToClipboard(copyText.value, '已复制消息')
}

// @ 引用 chip 点击：复用附件打开链路（presented artifact 同款），在会话工作区面板
// 定位并预览该文件。file_id 用 mention: 前缀避免与真实附件 id 混淆。
const handleMentionFileClick = (file: { path: string; name: string }) => {
  emit('openAttachment', {
    file_id: `mention:${file.path}`,
    filename: file.name,
    file_type: file.name.includes('.') ? file.name.split('.').pop()!.toLowerCase() : undefined,
    original_path: file.path,
  })
}

const getFileIconClass = (fileType?: string): string => fileIconNameByExtension(fileType)
</script>

<template>
  <div
    v-if="documentAnnotations.length"
    class="flex w-full flex-row-reverse flex-wrap items-start gap-1.5"
    title="本轮引用的文档选中内容"
  >
      <ElPopover
        v-for="annotation in documentAnnotations"
        :key="annotation.id || `${annotation.filePath}-${annotation.docPath}-${annotation.comment}`"
        placement="top-end"
        :width="420"
        trigger="hover"
      >
        <template #reference>
          <span class="flex max-w-[280px] items-center gap-1.5 rounded-full border border-amber-200/70 bg-amber-50/80 px-2.5 py-1 text-xs text-amber-800">
            <i class="fa-solid fa-highlighter text-[11px] shrink-0 text-amber-500"></i>
            <span class="truncate">
              {{ annotation.filePath.split('/').pop() }}
            </span>
          </span>
        </template>
        <div class="space-y-1.5 text-xs leading-relaxed text-slate-700">
          <div class="text-[10px] text-slate-400">{{ annotation.filePath }} · {{ annotation.docPath }}</div>
          <div v-if="annotation.quote" class="max-h-[120px] overflow-y-auto rounded bg-slate-50 px-2 py-1 text-slate-500">{{ annotation.quote }}</div>
        </div>
      </ElPopover>
  </div>
  <div
    v-if="quotedSnippets.length"
    class="flex w-full flex-row-reverse flex-wrap items-start gap-1.5"
    title="本轮引用的助手回复片段"
  >
      <ElPopover
        v-for="snippet in quotedSnippets"
        :key="snippet.id || snippet.text"
        placement="top-end"
        :width="380"
        trigger="hover"
      >
        <template #reference>
          <span class="flex max-w-[280px] items-center gap-1.5 rounded-full border border-slate-200/70 bg-white/80 px-2.5 py-1 text-xs text-slate-500">
            <i class="fa-solid fa-quote-left text-[11px] shrink-0 text-slate-400"></i>
            <span class="truncate">{{ snippet.text }}</span>
          </span>
        </template>
        <div class="max-h-[240px] overflow-y-auto whitespace-pre-wrap text-xs leading-relaxed text-slate-700">{{ snippet.text }}</div>
      </ElPopover>
  </div>
    <div
      v-if="mentionedFiles.length"
      class="flex w-full flex-row-reverse flex-wrap gap-1.5"
      title="本轮引用的工作区文件"
    >
      <button
        v-for="file in mentionedFiles"
        :key="file.path"
        type="button"
        class="flex items-center gap-1.5 rounded-full border border-[#1677FF]/20 bg-white/80 px-2.5 py-1 text-xs text-[#1F3A56] transition-colors duration-150 hover:border-[#1677FF]/40 hover:bg-white"
        :title="file.path"
        @click="handleMentionFileClick(file)"
      >
        <i class="fa-solid fa-at text-[11px] text-[#1677FF]"></i>
        <span class="max-w-[200px] truncate">{{ file.name }}</span>
      </button>
    </div>
    <div v-if="attachments.length" class="flex w-full flex-col gap-1.5">
      <button
        v-for="attachment in attachments"
        :key="attachment.file_id"
        type="button"
        class="flex items-center gap-2 rounded-lg border border-[#1677FF]/20 bg-white/80 px-2.5 py-1.5 text-left text-xs text-[#1F3A56] transition-colors duration-150 hover:bg-white hover:border-[#1677FF]/40"
        @click="handleAttachmentClick(attachment)"
      >
        <i :class="['text-[13px] text-[#1677FF]', getFileIconClass(attachment.file_type)]"></i>
        <span class="min-w-0 flex-1 truncate">{{ attachment.filename }}</span>
        <span v-if="formatFileSize(attachment.file_size)" class="shrink-0 text-[10px] text-gray-400">{{ formatFileSize(attachment.file_size) }}</span>
        <i class="fa-solid fa-chevron-right text-[9px] text-gray-400"></i>
      </button>
    </div>
    <div
      class="rounded-2xl rounded-br-md bg-[#1677FF]/10 px-4 py-2.5 text-sm leading-relaxed text-[#1F3A56] shadow-[0_2px_8px_rgba(59,130,246,0.12)]"
      :style="longMessage ? { maxHeight: USER_MESSAGE_SCROLL_MAX_HEIGHT, overflowY: 'auto' } : undefined"
    >
      <div class="whitespace-pre-wrap">{{ displayContent }}</div>
    </div>
    <div class="mr-1 flex items-center gap-1.5 text-[10px] text-gray-400">
      <span>{{ formatDateTimeValue(message.timestamp) }}</span>
      <button
        v-if="copyText"
        type="button"
        class="inline-flex h-5 items-center gap-1 rounded px-1 text-[10px] text-gray-400 transition-colors hover:bg-blue-500/5 hover:text-blue-500"
        title="复制已发送消息"
        aria-label="复制已发送消息"
        data-user-message-copy
        @click="handleCopy"
      >
        <i class="fa-regular fa-copy text-[11px]"></i>
        <span>复制</span>
      </button>
    </div>
</template>
