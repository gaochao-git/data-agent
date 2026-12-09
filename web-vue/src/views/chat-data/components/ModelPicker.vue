<script setup lang="ts">
/**
 * 模型选择 pill：两级筛选结构（参考 DeepSeek 官网）——
 * 主面板两行入口「模型 / 推理等级」，点进二级列表选择。
 * 思考三态与主对话口径一致：enableDeepThinking null 未触碰（展示回退模型
 * default_on）、true/false 用户显式选择；档位 null 跟随模型 default_effort。
 * off 映射 enableDeepThinking=false，其余档映射 true + thinkingEffort。
 * allowEmpty=true 时模型可空（列表含「系统默认」项），用于定时任务。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
// 悬浮能力卡使用模块统一层级变量
import '../styles/z-index.css'

// 本地结构化类型：与 types 的 ChatDataModelOption 同构（外部类型不得进入 defineProps）
interface ModelThinkingOption {
  mode: 'none' | 'optional' | 'forced'
  efforts: string[]
  default_on: boolean
  default_effort: string | null
}

interface ModelOption {
  id: string
  label: string
  /** 提供商；有值时展示为 provider/label，区分同名模型 */
  provider?: string
  /** 是否接受图片视觉输入（/config 下发；悬浮能力卡展示「图片/无图片」） */
  vlm?: boolean
  /** 上下文窗口（tokens，/config 下发；悬浮能力卡展示） */
  context_window?: number
  is_default?: boolean
  /** 思考能力声明（/config 下发）；缺省按 optional 处理。 */
  thinking?: ModelThinkingOption
}

interface Props {
  selectedModel: string
  modelOptions: ModelOption[]
  /** 三态：true/false 用户显式选择；null 未触碰（展示回退模型 default_on）。 */
  enableDeepThinking?: boolean | null
  /** 思考档位；null 未选择（展示回退模型 default_effort）。 */
  thinkingEffort?: string | null
  isGenerating?: boolean
  /** 允许不选模型（列表含「系统默认」项）。 */
  allowEmpty?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  enableDeepThinking: null,
  thinkingEffort: null,
  isGenerating: false,
  allowEmpty: false,
})

const emit = defineEmits<{
  'update:selectedModel': [value: string]
  'update:enableDeepThinking': [value: boolean]
  'update:thinkingEffort': [value: string]
}>()

/** off/on 是无 effort 声明时的哨兵档；其余键为模型元数据 effort 值（off/none 声明档后端按关形态发）。 */
const LEVEL_LABELS: Record<string, string> = { off: '关闭', on: '开启', none: '关闭', low: '低', medium: '中', high: '高', minimal: '最低', xhigh: '超高', ultra: '极高', max: '最大' }

const menuRef = ref<HTMLElement | null>(null)
const menuOpen = ref(false)

/** 展示名：有提供商时用 provider/label 前缀，让用户知道模型来自哪个供应商。 */
const displayLabel = (model: Pick<ModelOption, 'label' | 'provider'>) =>
  model.provider ? `${model.provider}/${model.label}` : model.label

const selectedModelLabel = computed(() => {
  if (!props.selectedModel) {
    // 定时任务场景（allowEmpty）：不选=回退系统默认；会话场景：空只有一种可能——
    // 注册表无可用模型，入口直接引导配置而不是误导性的「系统默认」
    return props.allowEmpty ? '系统默认' : '请配置模型'
  }
  const model = props.modelOptions.find(model => model.id === props.selectedModel)
  return model ? displayLabel(model) : props.selectedModel
})

/** 当前选中模型的思考能力声明。 */
const selectedModelThinking = computed(
  () => props.modelOptions.find(item => item.id === props.selectedModel)?.thinking ?? null
)

// ---- 档位形态（主对话/SQL 助手）----
/** 展示态开关：forced 恒开、none 恒关；optional 用户显式选择优先，未触碰回退 default_on。 */
const thinkingDisplayOn = computed(() => {
  const mode = selectedModelThinking.value?.mode
  if (mode === 'forced') return true
  if (mode === 'none') return false
  return props.enableDeepThinking ?? !!selectedModelThinking.value?.default_on
})
/** 档位选项：none 无档（不支持）；forced 恒开只列 efforts；optional 首列「关闭」（声明档已含 off 时去重）。 */
const thinkingLevelOptions = computed(() => {
  const thinking = selectedModelThinking.value
  if (!thinking || thinking.mode === 'none') return []
  if (thinking.mode === 'forced') {
    return thinking.efforts.length > 0 ? [...thinking.efforts] : ['on']
  }
  return [...new Set(['off', ...(thinking.efforts.length > 0 ? thinking.efforts : ['on'])])]
})
const thinkingEffortDisplay = computed(
  () => props.thinkingEffort ?? selectedModelThinking.value?.default_effort ?? null
)
/** 当前生效档位：关 → off；开 → 生效 effort（无声明归 on）。 */
const currentThinkingLevel = computed(() => {
  if (!thinkingDisplayOn.value) return 'off'
  const efforts = selectedModelThinking.value?.efforts ?? []
  if (efforts.length === 0) return 'on'
  return thinkingEffortDisplay.value ?? efforts[0]!
})
/** 触发器内联档位文案；模型不支持思考时不展示。 */
const thinkingLevelLabel = computed(() => {
  if (thinkingLevelOptions.value.length === 0) return ''
  return LEVEL_LABELS[currentThinkingLevel.value] ?? currentThinkingLevel.value
})

// ---- 模型能力卡（文本/图片、推理等级、上下文大小） ----
const formatContextWindow = (value?: number) => {
  if (!value || value <= 0) return '未配置'
  if (value >= 1024 * 1024) {
    const million = value / (1024 * 1024)
    return `${Number.isInteger(million) ? million : million.toFixed(1)}M`
  }
  if (value >= 1024) return `${Math.round(value / 1024)}K`
  return String(value)
}

/** 单个模型可选的推理档位（与主面板口径一致）。 */
const modelThinkingLevels = (model: ModelOption) => {
  const thinking = model.thinking
  if (!thinking || thinking.mode === 'none') return []
  if (thinking.mode === 'forced') {
    return thinking.efforts.length > 0 ? [...thinking.efforts] : ['on']
  }
  return [...new Set(['off', ...(thinking.efforts.length > 0 ? thinking.efforts : ['on'])])]
}

/** 单个模型当前生效档位：选中模型用用户选择，未选中模型用模型默认值。 */
const modelCurrentThinkingLevel = (model: ModelOption) => {
  const thinking = model.thinking
  if (!thinking || thinking.mode === 'none') return ''
  const isSelected = model.id === props.selectedModel
  const displayOn = thinking.mode === 'forced'
    ? true
    : (isSelected ? (props.enableDeepThinking ?? !!thinking.default_on) : !!thinking.default_on)
  if (!displayOn) return 'off'
  if (thinking.efforts.length === 0) return 'on'
  const effort = isSelected
    ? (props.thinkingEffort ?? thinking.default_effort)
    : thinking.default_effort
  return effort ?? thinking.efforts[0]!
}

// 能力卡悬浮态：带延迟隐藏，避免指针跨过行间间隙时闪烁消失
const hoveredModelId = ref('')
let hoverHideTimer: ReturnType<typeof setTimeout> | null = null

const clearHoverHideTimer = () => {
  if (hoverHideTimer) {
    clearTimeout(hoverHideTimer)
    hoverHideTimer = null
  }
}

// 能力卡固定宽度（须与模板 w-[248px] 同步）与相对模型行的间距
const CAPABILITY_CARD_WIDTH = 248
const CAPABILITY_CARD_GAP = 12
/** 能力卡默认在行右侧；右侧空间不足时翻转到左侧，避免被 overflow-hidden 容器裁切。 */
const cardOpenLeft = ref(false)

/** 会裁剪横向溢出的 overflow 取值。 */
const CLIPPING_OVERFLOW = new Set(['hidden', 'auto', 'scroll', 'clip'])

/** 向上查找最近裁剪容器的右边界（含视口），用于判断行右侧的可用宽度。 */
const resolveClipRight = (el: Element): number => {
  let boundary = window.innerWidth
  let node: Element | null = el.parentElement
  while (node) {
    const overflowX = window.getComputedStyle(node).overflowX
    if (CLIPPING_OVERFLOW.has(overflowX)) {
      const rect = node.getBoundingClientRect()
      if (rect.width > 0) boundary = Math.min(boundary, rect.right)
    }
    node = node.parentElement
  }
  return boundary
}

const showModelCard = (modelId: string, event?: Event) => {
  clearHoverHideTimer()
  hoveredModelId.value = modelId
  const rowEl = event?.currentTarget instanceof Element ? event.currentTarget : null
  if (rowEl) {
    const availableRight = resolveClipRight(rowEl) - rowEl.getBoundingClientRect().right
    cardOpenLeft.value = availableRight < CAPABILITY_CARD_WIDTH + CAPABILITY_CARD_GAP
  }
}

const scheduleHideModelCard = () => {
  clearHoverHideTimer()
  hoverHideTimer = setTimeout(() => {
    hoveredModelId.value = ''
  }, 140)
}

const hideModelCard = () => {
  clearHoverHideTimer()
  hoveredModelId.value = ''
}

const applyThinkingLevel = (level: string) => {
  if (level === 'off') {
    emit('update:enableDeepThinking', false)
    return
  }
  emit('update:enableDeepThinking', true)
  if (level !== 'on') emit('update:thinkingEffort', level)
}

/** 在能力卡内切换档位：非当前选中的模型先切换模型，再应用档位。 */
const selectModelThinkingLevel = (model: ModelOption, level: string) => {
  closeMenu()
  if (model.id === props.selectedModel) {
    applyThinkingLevel(level)
    return
  }
  // 父级切换模型时会重置思考意图，等这次重置完成后再落档位，避免首次点击被清空
  emit('update:selectedModel', model.id)
  void nextTick(() => applyThinkingLevel(level))
}

const openMenuPanel = () => {
  if (props.isGenerating) return
  menuOpen.value = !menuOpen.value
}

const closeMenu = () => {
  menuOpen.value = false
  hideModelCard()
}

const selectModel = (modelId: string) => {
  emit('update:selectedModel', modelId)
  closeMenu()
}

const handleDocumentClick = (event: MouseEvent) => {
  const target = event.target
  if (!(target instanceof Node)) return
  if (menuRef.value?.contains(target)) return
  closeMenu()
}

onMounted(() => {
  document.addEventListener('click', handleDocumentClick)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', handleDocumentClick)
  clearHoverHideTimer()
})
</script>

<template>
  <div ref="menuRef" class="relative">
    <div class="flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-1 hover:bg-black/[0.05]">
      <slot name="prefix" :thinking-on="thinkingDisplayOn">
        <i class="fa-solid fa-microchip text-[10px] text-gray-400"></i>
      </slot>
      <button
        type="button"
        :disabled="isGenerating"
        class="flex min-w-0 items-center gap-1.5 border-none bg-transparent p-0 text-xs text-gray-500 cursor-pointer"
        title="模型设置"
        @click="openMenuPanel"
      >
        <span class="model-trigger-label max-w-[200px] truncate text-gray-500">
          {{ selectedModelLabel }}
        </span>
        <span v-if="thinkingLevelLabel" class="shrink-0 text-gray-400">
          {{ thinkingLevelLabel }}
        </span>
        <i class="fa-solid fa-chevron-down text-[8px] text-gray-400"></i>
      </button>
    </div>
    <div
      v-if="menuOpen"
      data-model-picker-menu
      class="absolute right-0 bottom-8 z-50 w-[280px] max-w-[calc(100vw-24px)] rounded-lg border border-gray-200 bg-white py-1 text-xs text-gray-600 shadow-lg"
      @click.stop
    >
      <!-- 模型列表：点击直接选择；悬浮行展示能力与推理等级 -->
      <button
        v-if="allowEmpty"
        type="button"
        :class="[
          'flex w-full items-center justify-between gap-2 border-none bg-transparent px-3 py-1.5 text-left text-xs cursor-pointer',
          !selectedModel ? 'text-blue-600 bg-blue-50' : 'text-gray-600 hover:bg-gray-50'
        ]"
        @click="selectModel('')"
      >
        <span>系统默认</span>
        <span class="flex shrink-0 items-center gap-2">
          <span class="w-10 select-none text-right text-[10px] leading-none text-slate-400"></span>
          <span class="flex w-3 justify-center">
            <i v-if="!selectedModel" class="fa-solid fa-check text-[10px]"></i>
          </span>
        </span>
      </button>
      <div v-for="m in modelOptions" :key="m.id" class="relative">
        <button
          type="button"
          :class="[
            'flex w-full items-center justify-between gap-2 border-none bg-transparent px-3 py-1.5 text-left text-xs cursor-pointer',
            selectedModel === m.id ? 'text-blue-600 bg-blue-50' : 'text-gray-600 hover:bg-gray-50'
          ]"
          @click="selectModel(m.id)"
          @mouseenter="showModelCard(m.id, $event)"
          @mouseleave="scheduleHideModelCard"
          @focus="showModelCard(m.id, $event)"
          @blur="scheduleHideModelCard"
        >
          <span class="truncate">{{ displayLabel(m) }}</span>
          <span class="flex shrink-0 items-center gap-2">
            <span class="w-10 select-none text-right text-[10px] leading-none text-slate-400">
              {{ m.context_window ? formatContextWindow(m.context_window) : '' }}
            </span>
            <span class="flex w-3 justify-center">
              <i v-if="selectedModel === m.id" class="fa-solid fa-check text-[10px]"></i>
            </span>
          </span>
        </button>

        <!-- 悬浮能力卡：能力标签 + 推理等级直接切换 -->
        <div
          v-show="hoveredModelId === m.id"
          data-model-capability-card
          :class="[
            'model-capability-card absolute bottom-0 w-[248px] max-w-[calc(100vw-24px)] rounded-lg border border-gray-200 bg-white p-3 text-left shadow-xl',
            cardOpenLeft ? 'right-full mr-3' : 'left-full ml-3',
          ]"
          @click.stop
          @mouseenter="clearHoverHideTimer()"
          @mouseleave="scheduleHideModelCard"
          @focusin="clearHoverHideTimer()"
          @focusout="scheduleHideModelCard"
        >
          <!-- 指向模型行的箭头：右侧展开指向左，左侧翻转指向右 -->
          <svg
            v-if="!cardOpenLeft"
            class="absolute -left-[7px] bottom-3.5 h-3 w-2 text-white"
            viewBox="0 0 8 12"
            aria-hidden="true"
          >
            <path d="M8 0 0 6l8 6V0Z" fill="currentColor" />
            <path d="M8 0 0 6l8 6" fill="none" stroke="#e5e7eb" stroke-width="1" />
          </svg>
          <svg
            v-else
            class="absolute -right-[7px] bottom-3.5 h-3 w-2 text-white"
            viewBox="0 0 8 12"
            aria-hidden="true"
          >
            <path d="M0 0 8 6l-8 6V0Z" fill="currentColor" />
            <path d="M0 0 8 6l-8 6" fill="none" stroke="#e5e7eb" stroke-width="1" />
          </svg>
          <div class="flex items-center justify-between gap-2">
            <span class="truncate text-xs font-medium text-gray-800">{{ m.label }}</span>
            <span
              v-if="m.provider"
              class="shrink-0 rounded bg-gray-100 px-1.5 py-0.5 text-[10px] leading-none text-gray-500"
            >{{ m.provider }}</span>
          </div>

          <div class="mt-2 flex flex-wrap gap-1">
            <span class="inline-flex items-center gap-1 rounded bg-blue-50 px-1.5 py-0.5 text-[10px] leading-none text-blue-600">
              <i class="fa-solid fa-font text-[9px]"></i>文本
            </span>
            <span
              :class="[
                'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] leading-none',
                m.vlm ? 'bg-emerald-50 text-emerald-600' : 'bg-slate-100 text-slate-400'
              ]"
              :title="m.vlm ? '支持图片输入' : '不支持图片输入'"
            >
              <i class="fa-solid fa-image text-[9px]"></i>{{ m.vlm ? '图片' : '无图片' }}
            </span>
          </div>

          <div class="mt-2.5 border-t border-gray-100 pt-2">
            <div class="mb-1 text-[10px] text-gray-400">推理等级</div>
            <div v-if="modelThinkingLevels(m).length > 0" class="flex flex-wrap gap-1">
              <button
                v-for="level in modelThinkingLevels(m)"
                :key="level"
                type="button"
                :class="[
                  'rounded border px-1.5 py-0.5 text-[10px] transition-colors',
                  modelCurrentThinkingLevel(m) === level
                    ? 'border-blue-200 bg-blue-50 text-blue-600'
                    : 'border-gray-200 bg-white text-gray-500 hover:bg-gray-50'
                ]"
                :title="`思考档位：${LEVEL_LABELS[level] ?? level}`"
                @click.stop="selectModelThinkingLevel(m, level)"
              >{{ LEVEL_LABELS[level] ?? level }}</button>
            </div>
            <div v-else class="text-[10px] text-gray-400">不支持推理等级</div>
          </div>
        </div>
      </div>
      <div v-if="modelOptions.length === 0" class="px-3 py-2 text-xs text-gray-400">
        暂无可用模型，请在大模型管理页添加
      </div>
    </div>
  </div>
</template>

<style scoped>
.model-capability-card {
  z-index: var(--z-floating-tip);
}

/* 窄容器下收紧触发文案宽度；容器由外层 ChatInputBox 声明 */
@container (max-width: 560px) {
  .model-trigger-label {
    max-width: 130px;
  }
}

@container (max-width: 430px) {
  .model-trigger-label {
    max-width: 0;
  }
}
</style>
