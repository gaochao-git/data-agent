<script setup lang="ts">
/**
 * 顶部主模式页签栏（梯形页签）：只负责展示与派发切换意图。
 * 页签可见性由页面按宿主配置与功能开关计算后传入。
 */
import type { PropType } from 'vue'
import type { ViewMode } from '../types'

defineProps({
  modes: {
    type: Array as PropType<Array<{ key: ViewMode; label: string }>>,
    required: true
  },
  active: {
    type: String as PropType<ViewMode>,
    required: true
  }
})

const emit = defineEmits<{
  select: [mode: ViewMode]
}>()
</script>

<template>
  <div class="mode-tabs-strip flex h-10 items-end border-b border-[#B8C1CE] bg-[#EEF1F5] px-5">
    <div class="flex w-full min-w-0 items-center justify-between">
      <div class="mode-trapezoid shrink-0">
        <button
          v-for="(mode, index) in modes"
          :key="mode.key"
          :class="[
            'mode-trapezoid-item',
            index === 0 ? 'is-first' : '',
            index === modes.length - 1 ? 'is-last' : '',
            active === mode.key ? 'is-active' : ''
          ]"
          @click="emit('select', mode.key)"
        >
          <span>{{ mode.label }}</span>
        </button>
      </div>
    </div>
  </div>
</template>

<style>
/* 窄视口横向滚动：页签最小宽度之和超出容器时可左右滑动，不被父级裁切 */
.mode-tabs-strip {
  overflow-x: auto;
  overflow-y: hidden;
  scrollbar-width: none;
}

.mode-tabs-strip::-webkit-scrollbar {
  display: none;
}

.mode-trapezoid {
  display: flex;
  align-items: flex-end;
  gap: 0;
  width: auto;
  max-width: none;
  height: 36px;
  padding: 0;
  background: transparent;
  border: none;
  position: relative;
  isolation: isolate;
}

.mode-trapezoid-item {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 32px;
  min-width: 104px;
  padding: 0 16px;
  font-size: 13px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  color: #334155;
  transition: color 160ms ease;
  margin-right: -6px;
  z-index: 1;
}

.mode-trapezoid-item::before {
  content: '';
  position: absolute;
  inset: 0;
  background: #e8f4ff;
  border: 1px solid #b6bfcc;
  border-bottom: none;
  border-radius: 0;
  z-index: -1;
}

.mode-trapezoid-item.is-first::before {
  border-top-left-radius: 6px;
}

.mode-trapezoid-item.is-last::before {
  border-top-right-radius: 6px;
}

.mode-trapezoid-item::after {
  content: none;
}

.mode-trapezoid-item:hover {
  color: #1f2937;
  z-index: 2;
}

.mode-trapezoid-item:hover::before {
  background: #edf7ff;
}

.mode-trapezoid-item.is-active {
  color: #1f3c56;
  font-weight: 600;
  height: 38px;
  padding-bottom: 1px;
  z-index: 4;
  margin-bottom: -2px;
}

.mode-trapezoid-item.is-active::before {
  background: #ffffff;
  border-color: #b6bfcc;
  border-bottom: none;
  border-radius: 7px 7px 0 0;
}
</style>
