/**
 * 智能问数后台管理外壳。
 *
 * 两种承载形态共用同一份主体（``ChatDataAdminBody.vue``）：
 * - 默认弹窗态：沿用历史入口（窄屏/局部弹窗）；
 * - ``inline`` 页签态：作为顶部主模式页签「后台管理」的内容区，占满整页宽度。
 */
<script setup lang="ts">
import { computed } from 'vue'
import { Close } from '@element-plus/icons-vue'
import ChatDataAdminBody from './ChatDataAdminBody.vue'

const props = withDefaults(defineProps<{
  modelValue: boolean
  inline?: boolean
}>(), {
  inline: false
})

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  'datasources-updated': []
}>()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value)
})
</script>

<template>
  <div v-if="inline" class="flex h-full min-h-0 w-full min-w-0 flex-col">
    <div class="flex min-h-0 flex-1 overflow-hidden">
      <ChatDataAdminBody
        variant="page"
        class="min-h-0 flex-1"
        @datasources-updated="emit('datasources-updated')"
      />
    </div>
  </div>

  <el-dialog v-else v-model="visible" width="min(1440px, 96vw)" :show-close="false">
    <template #header>
      <div class="flex items-center justify-between">
        <div class="flex items-center gap-2 text-sm font-medium text-slate-700">
          <i class="fa-solid fa-gear text-xs text-slate-400"></i>
          <span>后台管理</span>
        </div>
        <div class="flex items-center gap-2">
          <el-button :icon="Close" circle size="small" @click="visible = false" />
        </div>
      </div>
    </template>

    <ChatDataAdminBody class="h-[min(700px,72vh)]" @datasources-updated="emit('datasources-updated')" />
  </el-dialog>
</template>
