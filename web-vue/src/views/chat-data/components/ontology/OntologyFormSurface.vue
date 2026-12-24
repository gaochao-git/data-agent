<script setup lang="ts">
/**
 * 本体表单外壳。
 *
 * 默认渲染 el-dialog；对象类型与关系类型的新建、编辑由 inline=true 切换为
 * 右侧区域内的表单，避免遮挡左侧树。
 */
const visible = defineModel<boolean>({ default: false })

defineProps({
  inline: { type: Boolean, default: false },
  width: { type: String, default: 'min(680px, 94vw)' },
  appendToBody: { type: Boolean, default: true },
  closeOnClickModal: { type: Boolean, default: false },
})
</script>

<template>
  <el-dialog
    v-if="!inline"
    v-model="visible"
    :width="width"
    :append-to-body="appendToBody"
    :close-on-click-modal="closeOnClickModal"
  >
    <template #header>
      <slot name="header" />
    </template>
    <slot />
    <template #footer>
      <slot name="footer" />
    </template>
  </el-dialog>

  <section
    v-else-if="visible"
    class="flex h-full min-h-0 flex-col bg-white"
    data-testid="ontology-inline-form"
  >
    <header class="flex shrink-0 items-start gap-3 border-b border-slate-100 px-4 py-3">
      <div class="min-w-0 flex-1">
        <slot name="header" />
      </div>
      <el-button
        link
        size="small"
        class="!p-0 text-slate-400 hover:text-slate-600"
        aria-label="关闭新建表单"
        @click="visible = false"
      >
        <i class="fa-solid fa-xmark"></i>
      </el-button>
    </header>
    <div class="min-h-0 flex-1 overflow-y-auto px-4 py-3">
      <slot />
    </div>
    <footer class="flex shrink-0 items-center justify-end gap-2 border-t border-slate-100 px-4 py-3">
      <slot name="footer" />
    </footer>
  </section>
</template>
