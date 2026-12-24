<script setup lang="ts">
/**
 * 新建关系类型（Backing object）的步骤轨道，对齐原型里的 Step 1–4 样式。
 * 只负责展示，不改变任何表单/保存语义。
 */
defineProps<{
  currentStep: number
}>()

const steps = [
  { label: '关系类型', caption: '选择实现方式' },
  { label: '关联资源', caption: '对象与前置关联' },
  { label: '关系类型名称', caption: 'API 名与导航名' },
  { label: '保存位置', caption: '确认并创建' },
] as const
</script>

<template>
  <ol class="m-0 flex shrink-0 list-none flex-col p-0" aria-label="Backing object 创建步骤">
    <template v-for="(step, index) in steps" :key="step.label">
      <li
        class="flex items-center gap-3 rounded-lg px-2.5 py-2"
        :class="index + 1 === currentStep ? 'bg-blue-50' : ''"
      >
        <span
          class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-[11px] font-semibold"
          :class="index + 1 < currentStep
            ? 'border-blue-200 bg-blue-50 text-blue-600'
            : index + 1 === currentStep
              ? 'border-blue-600 bg-blue-600 text-white'
              : 'border-slate-300 bg-white text-slate-400'"
        >
          <i v-if="index + 1 < currentStep" class="fa-solid fa-check text-[10px]"></i>
          <template v-else>{{ index + 1 }}</template>
        </span>
        <span class="min-w-0">
          <span
            class="block text-[12.5px] font-semibold leading-5"
            :class="index + 1 < currentStep
              ? 'text-slate-600'
              : index + 1 === currentStep
                ? 'text-blue-700'
                : 'text-slate-400'"
          >
            {{ step.label }}
          </span>
          <span
            class="mt-0.5 block text-[10.5px] leading-4"
            :class="index + 1 === currentStep ? 'text-blue-500/80' : 'text-slate-400'"
          >
            {{ step.caption }}
          </span>
        </span>
      </li>
      <li
        v-if="index < steps.length - 1"
        aria-hidden="true"
        class="ml-[22px] h-4 w-px"
        :class="index + 1 < currentStep ? 'bg-blue-200' : 'bg-slate-200'"
      ></li>
    </template>
  </ol>
</template>
