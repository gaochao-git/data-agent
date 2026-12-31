<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isScrolledToBottom } from '../../utils/scrollFollow'

interface Props {
  open: boolean
  title?: string
  subtitle?: string
  triggerLabel?: string
  showTrigger?: boolean
  /** 是否渲染面板头部的关闭按钮（✕）。调用方若已有其它开关入口可传 false 隐藏。 */
  showClose?: boolean
  /** 内容增长时贴底自动跟随（与主对话同一口径：距底 100px 内跟随，用户上翻暂停） */
  autoFollow?: boolean
  /** 内容自己铺满并内部滚动（文件管理树 / 文件预览），关闭面板整体滚动 */
  fillBody?: boolean
  /** 是否显示 tab 次级工具条（避免只有空行时也占一条高度） */
  showSubheader?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  title: '工作区',
  subtitle: '',
  triggerLabel: '工作区',
  showTrigger: true,
  showClose: true,
  autoFollow: false,
  fillBody: false,
  showSubheader: false,
})

const emit = defineEmits<{
  open: []
  close: []
}>()

defineExpose({
  /** 面板内容滚动位置（tab 切换时保存/恢复，避免定位丢失） */
  getBodyScrollTop: () => bodyRef.value?.scrollTop ?? 0,
  /** 向上翻页补入旧内容后，用滚动高度差补偿视口位置。 */
  getBodyScrollHeight: () => bodyRef.value?.scrollHeight ?? 0,
  setBodyScrollTop: (top: number) => {
    const element = bodyRef.value
    if (!element) return
    element.scrollTop = Math.max(top, 0)
    // 恢复位置后按真实位置重算贴底态，避免随后的跟随逻辑把位置又拉回底部
    bodyNearBottom.value = isScrolledToBottom(element)
  },
  scrollBodyToBottom: () => {
    const element = bodyRef.value
    if (!element) return
    element.scrollTop = element.scrollHeight
    bodyNearBottom.value = true
  },
})

const MIN_PANEL_WIDTH = 320
const MAX_PANEL_WIDTH = 900
// 会话区至少要保留的宽度，避免拖拽把对话挤成 0 宽
const MIN_CHAT_WIDTH = 280

// 宽度：null 表示沿用样式表的 `w-[40%]`（含 min/max clamp），首次拖拽后转为固定 px
const panelWidth = ref<number | null>(null)

// ---- 内容贴底跟随（子智能体过程流式增长时自动滚到最新）----
// 与主对话共用 isScrolledToBottom（100px 阈值）：用户上翻查看历史即暂停，
// 滚回底部附近后内容继续增长时自动恢复跟随。
const bodyRef = ref<HTMLElement | null>(null)
const bodyNearBottom = ref(true)
let bodyMutationObserver: MutationObserver | null = null
let followFrame: number | null = null
// 「回到最新」的平滑滚动帧：期间保持跟随态，用户反向滚动时立即让位。
let latestFrame: number | null = null
let latestTop = 0

const cancelLatestScroll = () => {
  if (latestFrame === null) return
  cancelAnimationFrame(latestFrame)
  latestFrame = null
}

const scheduleFollowScroll = () => {
  if (!props.autoFollow || !bodyNearBottom.value || followFrame !== null) return
  followFrame = requestAnimationFrame(() => {
    followFrame = null
    const element = bodyRef.value
    if (element && bodyNearBottom.value) element.scrollTop = element.scrollHeight
  })
}

const handleBodyScroll = () => {
  const element = bodyRef.value
  if (!element) return
  if (latestFrame !== null) {
    // 平滑回底途中：用户向上滚就停止动画并交还控制权，否则持续保持跟随态
    if (element.scrollTop < latestTop) {
      cancelLatestScroll()
      // 赋回当前值可中断浏览器原生的平滑滚动动画
      const interruptedTop = element.scrollTop
      element.scrollTop = interruptedTop
      bodyNearBottom.value = isScrolledToBottom(element)
      return
    }
    latestTop = element.scrollTop
    bodyNearBottom.value = true
    return
  }
  bodyNearBottom.value = isScrolledToBottom(element)
}

/**
 * 用户上翻后点「回到最新」：平滑滚到底部，滚动期间不因中间位置把按钮重新弹出；
 * 停稳后按真实位置校正跟随态。与主对话的 scrollToLatest 同一口径。
 */
const scrollToLatest = () => {
  const element = bodyRef.value
  if (!element) return
  cancelLatestScroll()
  bodyNearBottom.value = true
  if (typeof element.scrollTo !== 'function') {
    element.scrollTop = element.scrollHeight
    return
  }
  element.scrollTo({ top: element.scrollHeight, behavior: 'smooth' })
  latestTop = element.scrollTop
  // 负初值给出平滑滚动启动宽限，避免起手几帧就被判定为「已停稳」
  let stableFrames = -6
  const settle = () => {
    if (element !== bodyRef.value) {
      latestFrame = null
      return
    }
    if (element.scrollTop < latestTop) {
      latestFrame = null
      bodyNearBottom.value = isScrolledToBottom(element)
      return
    }
    if (element.scrollTop !== latestTop) {
      latestTop = element.scrollTop
      stableFrames = 0
      latestFrame = requestAnimationFrame(settle)
      return
    }
    if (++stableFrames < 2) {
      latestFrame = requestAnimationFrame(settle)
      return
    }
    latestFrame = null
    bodyNearBottom.value = isScrolledToBottom(element)
  }
  latestFrame = requestAnimationFrame(settle)
}

const stopFollow = () => {
  bodyMutationObserver?.disconnect()
  bodyMutationObserver = null
  cancelLatestScroll()
  if (followFrame !== null) {
    cancelAnimationFrame(followFrame)
    followFrame = null
  }
}

const startFollow = () => {
  stopFollow()
  const element = bodyRef.value
  if (!element) return
  bodyNearBottom.value = true
  bodyMutationObserver = new MutationObserver(scheduleFollowScroll)
  bodyMutationObserver.observe(element, { childList: true, subtree: true, characterData: true })
}

/**
 * 跟随开关与面板可见性必须一起判定：面板是 v-if 渲染的，点开工具详情时
 * autoFollow 变 true 的那一刻 body 还没挂载，只监听 autoFollow 会拿到空 ref
 * → observer 永远不挂，表现为「不自动滚、底部内容看不到」。统一等 DOM 更新后再挂。
 */
const syncFollow = async () => {
  await nextTick()
  if (!props.autoFollow || !props.open) {
    stopFollow()
    return
  }
  if (!bodyMutationObserver) startFollow()
  // 不强制贴底：用户切回某个 tab 时可能正停在中间，强制 true 会被跟随逻辑拉回底部
  const element = bodyRef.value
  if (element) bodyNearBottom.value = isScrolledToBottom(element)
  if (bodyNearBottom.value) scheduleFollowScroll()
}

// Esc 兜底关闭：钻到工具详情层后，头部入口可能被遮挡或不可达；
// 输入框/可编辑区里的 Esc 留给控件自己处理，避免误关面板。
const handleWindowKeydown = (event: KeyboardEvent) => {
  if (!props.open || event.key !== 'Escape' || event.defaultPrevented) return
  const target = event.target
  if (target instanceof HTMLElement) {
    const tag = target.tagName
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable) return
  }
  emit('close')
}

onMounted(() => {
  window.addEventListener('keydown', handleWindowKeydown)
  void syncFollow()
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleWindowKeydown)
  stopFollow()
})
watch([() => props.autoFollow, () => props.open], () => { void syncFollow() }, { flush: 'post' })
const isResizing = ref(false)
const panelRef = ref<HTMLElement | null>(null)
let detachResizeListeners: (() => void) | null = null

// 上限取决于父容器实际可用宽度，而非视口——父容器被左右两栏挤占后往往远小于视口
const maxAllowedWidth = () => {
  const container = panelRef.value?.parentElement
  const available = container?.getBoundingClientRect().width ?? window.innerWidth
  return Math.max(MIN_PANEL_WIDTH, Math.min(MAX_PANEL_WIDTH, Math.round(available - MIN_CHAT_WIDTH)))
}

const clampPanelWidth = (width: number, upper: number = maxAllowedWidth()) => (
  Math.max(MIN_PANEL_WIDTH, Math.min(upper, Math.round(width)))
)

const panelStyle = computed(() => (panelWidth.value === null ? undefined : {
  width: `${panelWidth.value}px`,
  // 内联覆盖 min-w-[380px] / max-w-[580px]，否则拖拽会被样式表的 clamp 顶回去
  minWidth: `${MIN_PANEL_WIDTH}px`,
  maxWidth: `${MAX_PANEL_WIDTH}px`,
}))

const stopResize = () => {
  isResizing.value = false
  document.body.classList.remove('is-resizing')
  detachResizeListeners?.()
  detachResizeListeners = null
}

const startResize = (event: MouseEvent) => {
  const panel = panelRef.value
  if (!panel) return
  event.preventDefault()
  const startX = event.clientX
  const startWidth = panel.getBoundingClientRect().width
  // 容器已放不下当前宽度时（默认 40% / 380 可能已超）只允许变窄、不再变宽，避免一按就跳变
  const dragMax = Math.max(startWidth, maxAllowedWidth())
  isResizing.value = true
  document.body.classList.add('is-resizing')

  const onMove = (moveEvent: MouseEvent) => {
    // 面板贴右，鼠标左移 => 面板变宽
    panelWidth.value = clampPanelWidth(startWidth + (startX - moveEvent.clientX), dragMax)
  }
  const onUp = () => stopResize()
  const onWindowResize = () => {
    if (panelWidth.value !== null) panelWidth.value = clampPanelWidth(panelWidth.value)
  }

  // capture 保证光标移出面板甚至移出窗口后仍持续收到事件
  document.addEventListener('mousemove', onMove, true)
  document.addEventListener('mouseup', onUp, true)
  window.addEventListener('resize', onWindowResize)
  detachResizeListeners = () => {
    document.removeEventListener('mousemove', onMove, true)
    document.removeEventListener('mouseup', onUp, true)
    window.removeEventListener('resize', onWindowResize)
  }
}

onBeforeUnmount(stopResize)
</script>

<template>
  <button
    v-if="showTrigger && !open"
    type="button"
    class="absolute right-3 top-1/2 z-10 flex -translate-y-1/2 flex-col items-center gap-1 rounded-l-xl border border-r-0 border-slate-200 bg-white px-2.5 py-3 text-xs font-medium text-slate-500 shadow-[0_8px_24px_rgba(15,23,42,0.12)] transition-colors hover:bg-blue-50 hover:text-blue-700"
    @click="emit('open')"
  >
    <span class="[writing-mode:vertical-rl] tracking-wider">{{ triggerLabel }}</span>
  </button>

  <aside
    v-if="open"
    ref="panelRef"
    class="relative flex min-h-0 w-[40%] min-w-[380px] max-w-[580px] flex-col border-l border-slate-200 bg-white"
    :style="panelStyle"
  >
    <!-- 左边缘拖拽调宽 -->
    <div
      class="group absolute left-0 top-0 z-10 h-full w-1.5 cursor-col-resize transition-colors"
      :class="isResizing ? 'bg-blue-400/60' : 'hover:bg-blue-300/60'"
      @mousedown="startResize"
    >
      <div
        class="absolute left-1/2 top-1/2 h-8 w-0.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-slate-300 transition-colors group-hover:bg-blue-400"
        :class="{ 'bg-blue-400': isResizing }"
      />
    </div>

    <div
      class="flex items-center gap-3 border-b border-slate-100 px-4"
      :class="$slots.tabs ? 'h-12' : 'h-14'"
    >
      <div class="flex min-w-0 flex-1 items-center gap-2">
        <!-- 面板 tab 条：调用方提供时替代标题区（tab 即身份，不再重复标题/副标题） -->
        <slot name="tabs">
          <div class="min-w-0">
            <div class="truncate text-sm font-semibold text-slate-800">{{ title }}</div>
            <div v-if="subtitle" class="mt-0.5 truncate font-mono text-xs text-slate-400">
              {{ subtitle }}
            </div>
          </div>
        </slot>

      </div>
      <!-- 头部附加信息（如工作区文件数量）：靠右对齐，
           与下方文件树里目录行右端的数量徽标落在同一条竖线上，整体更统一。
           标题组是 flex-1，插槽放在它之后即被推到行尾。 -->
      <slot name="header-extra" />
      <!-- 关闭按钮：工具栏右上角已有同功能的开关按钮，调用方传 show-close=false 时隐藏。
           保留实现而非删除，需要时把 :show-close="false" 去掉即可恢复。 -->
      <button
        v-if="showClose"
        type="button"
        class="h-8 w-8 rounded-md border border-slate-200 bg-white text-slate-500 hover:bg-slate-50"
        @click="emit('close')"
      >
        <i class="fa-solid fa-xmark"></i>
      </button>
    </div>
    <!-- tab 自己的次级工具条（如子智能体的模式切换/上下文用量）：固定一条、不侵入 tab 条 -->
    <div
      v-if="showSubheader && $slots.subheader"
      class="flex shrink-0 items-center gap-2 border-b border-slate-100 px-4 py-1.5"
    >
      <slot name="subheader" />
    </div>
    <div
      ref="bodyRef"
      class="min-h-0 flex-1 p-4"
      :class="fillBody ? 'flex flex-col overflow-hidden' : 'overflow-auto'"
      data-side-panel-body
      @scroll.passive="handleBodyScroll"
    >
      <slot />
    </div>

    <!-- 用户上翻后暂停跟随：显式给一个回到底部的入口，点击后恢复贴底。
         放在滚动容器外，不随内容滚动，也不占用正文高度。 -->
    <button
      v-if="autoFollow && !bodyNearBottom"
      type="button"
      class="absolute bottom-4 left-1/2 z-10 inline-flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 shadow-[0_6px_16px_rgba(15,23,42,0.14)] transition-colors hover:border-blue-200 hover:text-[#1677FF]"
      data-side-panel-latest
      title="回到最新"
      aria-label="回到最新"
      @click="scrollToLatest"
    >
      <i class="fa-solid fa-chevron-down text-[10px]"></i>
      <span>回到最新</span>
    </button>
  </aside>
</template>
