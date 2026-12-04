<script setup lang="ts">
/**
 * 待处理消息胶囊：与任务计划、子智能体共用运行态胶囊样式。
 * 队列明细放进浮层，避免常驻面板挤压输入区。
 */
import { computed } from 'vue'
import type { PropType } from 'vue'
import type { InboxQueueItem } from '../../utils/inboxQueue'

const props = defineProps({
  items: { type: Array as PropType<InboxQueueItem[]>, default: () => [] },
  visible: { type: Boolean, default: false },
  activeRunStatus: { type: String, default: '' },
  hasActiveRun: { type: Boolean, default: false },
  isGenerating: { type: Boolean, default: false },
  editingId: { type: String, default: '' },
  editingDraft: { type: String, default: '' },
  executingQueueMessageId: { type: String, default: '' },
  actionBusy: { type: Boolean, default: false },
})

const emit = defineEmits<{
  'update:visible': [value: boolean]
  'update:editingDraft': [value: string]
  startEdit: [item: InboxQueueItem]
  cancelEdit: []
  saveEdit: [item: InboxQueueItem]
  toggleType: [item: InboxQueueItem]
  remove: [item: InboxQueueItem]
  execute: [item: InboxQueueItem]
}>()

const visibleModel = computed({
  get: () => props.visible,
  set: (value: boolean) => emit('update:visible', value),
})

const editingDraftModel = computed({
  get: () => props.editingDraft,
  set: (value: string) => emit('update:editingDraft', value),
})

const queueHint = computed(() => (
  props.activeRunStatus === 'waiting_user'
    ? '请先回答智能体问题，恢复后继续处理队列'
    : '发送默认下一轮处理，可手动立即插入'
))

const itemStatusText = (item: InboxQueueItem): string => {
  if (item.status === 'submitting') return '入队中'
  if (item.status === 'claimed' || item.status === 'consumed') return '处理中'
  return '等待处理'
}
</script>

<template>
  <el-popover
    v-model:visible="visibleModel"
    placement="top"
    :width="500"
    trigger="click"
    :teleported="true"
    :persistent="false"
  >
    <template #reference>
      <button
        type="button"
        class="flex w-fit items-center gap-1.5 whitespace-nowrap rounded-full border border-slate-200 bg-white px-2.5 py-1 text-xs text-slate-600 shadow-sm transition-colors hover:border-slate-300 hover:bg-slate-50 focus:outline-none"
        title="查看待处理消息"
        aria-haspopup="dialog"
        :aria-expanded="visibleModel"
      >
        <i class="fa-solid fa-inbox text-[11px] text-amber-500"></i>
        <span>队列 {{ items.length }}</span>
      </button>
    </template>

    <div class="flex max-h-[320px] flex-col">
      <div class="flex items-start gap-2 border-b border-slate-100 pb-2">
        <div class="min-w-0">
          <div class="text-[12px] font-medium text-slate-600">{{ items.length }} 个队列任务</div>
          <div class="mt-0.5 text-[10px] leading-4 text-slate-400">{{ queueHint }}</div>
        </div>
      </div>
      <div class="min-h-0 overflow-y-auto pt-1">
        <div
          v-for="item in items"
          :key="item.clientId"
          class="group flex items-center gap-2.5 border-b border-slate-100 px-1 py-2 text-sm text-slate-700 last:border-b-0"
        >
          <span
            class="shrink-0 rounded px-1.5 py-0.5 text-[10px]"
            :class="item.queueType === 'next-step' ? 'bg-amber-50 text-amber-600' : 'bg-slate-100 text-slate-500'"
          >{{ item.queueType === 'next-step' ? '立即' : '下轮' }}</span>

          <input
            v-if="editingId === item.messageId"
            v-model="editingDraftModel"
            type="text"
            autofocus
            class="min-w-0 flex-1 rounded border border-[#1677FF]/50 bg-white px-2 py-1 text-sm text-slate-700 outline-none focus:border-[#1677FF]"
            placeholder="修改消息内容"
            @keydown.enter.prevent="emit('saveEdit', item)"
            @keydown.esc.prevent="emit('cancelEdit')"
          />
          <span v-else class="min-w-0 flex-1 truncate" :title="item.content">{{ item.content }}</span>

          <span v-if="editingId !== item.messageId" class="flex shrink-0 items-center gap-1 text-[10px] text-slate-400">
            <i v-if="!item.messageId" class="fa-solid fa-circle-notch fa-spin text-[9px]"></i>
            <span>{{ itemStatusText(item) }}</span>
            <button
              v-if="item.messageId && item.status === 'pending' && !hasActiveRun && !isGenerating"
              type="button"
              class="flex shrink-0 cursor-pointer appearance-none items-center gap-1 rounded-md border-0 bg-[#1677FF] px-2 py-1 font-[inherit] text-[10px] font-medium text-white transition-colors hover:bg-[#1677FF]/85 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="Boolean(executingQueueMessageId) || actionBusy"
              title="执行这条消息"
              @click="emit('execute', item)"
            >
              <i
                :class="executingQueueMessageId === item.messageId ? 'fa-solid fa-spinner fa-spin text-[9px]' : 'fa-solid fa-play text-[9px]'"
              ></i>
              执行
            </button>
            <button
              v-if="item.messageId && hasActiveRun && activeRunStatus !== 'waiting_user'"
              type="button"
              class="flex shrink-0 cursor-pointer appearance-none items-center gap-1 rounded-md border-0 px-2 py-1 font-[inherit] text-[10px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50"
              :class="item.queueType === 'next-step' ? 'bg-slate-100 text-slate-500 hover:bg-slate-200' : 'bg-blue-50 text-[#1677FF] hover:bg-blue-100'"
              :disabled="actionBusy"
              :title="item.queueType === 'next-step' ? '改为下一轮处理' : '立即插入当前对话'"
              @click="emit('toggleType', item)"
            >
              <i :class="item.queueType === 'next-step' ? 'fa-solid fa-arrow-right-arrow-left text-[9px]' : 'fa-solid fa-bolt text-[9px]'"></i>
              {{ item.queueType === 'next-step' ? '转下轮' : '立即插入' }}
            </button>
            <button
              v-if="item.messageId"
              type="button"
              class="flex h-6 w-6 cursor-pointer appearance-none items-center justify-center rounded-md border-0 bg-slate-50 p-0 text-slate-400 transition-colors hover:bg-blue-50 hover:text-[#1677FF] disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="actionBusy"
              title="编辑"
              @click="emit('startEdit', item)"
            >
              <i class="fa-solid fa-pen text-[9px]"></i>
            </button>
            <button
              type="button"
              class="flex h-6 w-6 cursor-pointer appearance-none items-center justify-center rounded-md border-0 bg-slate-50 p-0 text-slate-400 transition-colors hover:bg-red-50 hover:text-red-500 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="actionBusy"
              title="移除"
              @click="emit('remove', item)"
            >
              <i class="fa-solid fa-xmark text-[10px]"></i>
            </button>
          </span>

          <span v-else class="flex shrink-0 items-center gap-1.5 text-[10px]">
            <button
              type="button"
              class="cursor-pointer appearance-none rounded-md border-0 bg-[#1677FF] px-2 py-1 font-[inherit] text-white transition-colors hover:bg-[#1677FF]/85 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="actionBusy"
              title="保存修改"
              @click="emit('saveEdit', item)"
            >
              <i class="fa-solid fa-check text-[9px]"></i>
              保存
            </button>
            <button
              type="button"
              class="cursor-pointer appearance-none rounded-md border-0 bg-slate-100 px-2 py-1 font-[inherit] text-slate-500 transition-colors hover:bg-slate-200 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="actionBusy"
              title="取消编辑"
              @click="emit('cancelEdit')"
            >
              取消
            </button>
          </span>
        </div>
      </div>
    </div>
  </el-popover>
</template>
