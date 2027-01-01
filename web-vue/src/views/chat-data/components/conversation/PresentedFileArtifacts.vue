<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { PropType } from 'vue'

type PresentedFileArtifactType = 'document' | 'spreadsheet' | 'presentation' | 'markdown' | 'html' | 'yaml' | 'image'

interface PresentedFileArtifact {
  path: string
  name: string
  artifactType: PresentedFileArtifactType
}

interface ArtifactDisplayMeta {
  icon: string
  iconClass: string
}

const props = defineProps({
  artifacts: {
    type: Array as PropType<PresentedFileArtifact[]>,
    default: () => [],
  },
})

const emit = defineEmits<{
  preview: [artifact: PresentedFileArtifact]
  download: [artifact: PresentedFileArtifact]
}>()

const displayMeta: Record<PresentedFileArtifactType, ArtifactDisplayMeta> = {
  document: {
    icon: 'fa-regular fa-file-word',
    iconClass: 'bg-blue-600 text-white',
  },
  spreadsheet: {
    icon: 'fa-regular fa-file-excel',
    iconClass: 'bg-emerald-600 text-white',
  },
  presentation: {
    icon: 'fa-regular fa-file-powerpoint',
    iconClass: 'bg-orange-600 text-white',
  },
  markdown: {
    icon: 'fa-regular fa-file-lines',
    iconClass: 'bg-slate-700 text-white',
  },
  html: {
    icon: 'fa-brands fa-html5',
    iconClass: 'bg-indigo-600 text-white',
  },
  yaml: {
    icon: 'fa-solid fa-file-code',
    iconClass: 'bg-cyan-600 text-white',
  },
  image: {
    icon: 'fa-regular fa-image',
    iconClass: 'bg-violet-600 text-white',
  },
}

const getDisplayMeta = (artifactType: PresentedFileArtifactType): ArtifactDisplayMeta => displayMeta[artifactType]

/** 折叠态最多展示的产物数；一次性 18 个平铺会把消息区撑满整屏。 */
const COLLAPSED_COUNT = 3

const expanded = ref(false)
const hiddenCount = computed(() => Math.max(props.artifacts.length - COLLAPSED_COUNT, 0))
const visibleArtifacts = computed(() =>
  expanded.value ? props.artifacts : props.artifacts.slice(0, COLLAPSED_COUNT)
)

// 首项变化视为切换了消息：组件实例会被复用，展开状态不能带到另一条消息上
watch(
  () => props.artifacts[0]?.path ?? '',
  () => {
    expanded.value = false
  }
)
</script>

<template>
  <div v-if="props.artifacts.length" class="mt-3">
    <div
      class="space-y-2"
      :class="expanded && hiddenCount > 0 ? 'max-h-[480px] overflow-y-auto overscroll-contain pr-1' : ''"
    >
      <div
        v-for="artifact in visibleArtifacts"
        :key="artifact.path"
        :data-artifact-path="artifact.path"
        class="relative flex cursor-pointer items-center justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 transition-colors hover:bg-slate-100/70"
      >
        <button
          type="button"
          data-artifact-preview-area="true"
          class="flex min-w-0 flex-1 items-center gap-2.5 rounded-md text-left after:absolute after:inset-0 after:content-['']"
          :title="`预览 ${artifact.name}`"
          :aria-label="`预览 ${artifact.name}`"
          @click="emit('preview', artifact)"
        >
          <span
            class="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md"
            :class="getDisplayMeta(artifact.artifactType).iconClass"
          >
            <i class="text-sm" :class="getDisplayMeta(artifact.artifactType).icon"></i>
          </span>
          <div class="min-w-0">
            <div class="truncate text-sm font-semibold text-slate-800">{{ artifact.name }}</div>
          </div>
        </button>
        <div class="relative z-10 flex shrink-0 items-center">
          <button
            type="button"
            class="flex h-8 w-8 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-600 hover:bg-slate-100"
            :title="`下载 ${artifact.name}`"
            :aria-label="`下载 ${artifact.name}`"
            data-artifact-action="download"
            @click.stop="emit('download', artifact)"
          >
            <i class="fa-solid fa-download text-xs"></i>
          </button>
        </div>
      </div>
    </div>
    <button
      v-if="hiddenCount > 0"
      type="button"
      data-artifact-toggle="true"
      class="mt-2 flex w-full items-center justify-center gap-1 rounded-md border border-slate-200 bg-white py-1.5 text-[11px] text-slate-600 hover:bg-slate-50"
      @click="expanded = !expanded"
    >
      <i class="fa-solid" :class="expanded ? 'fa-chevron-up' : 'fa-chevron-down'"></i>
      {{ expanded ? '收起' : `展开全部 ${props.artifacts.length} 个文件` }}
    </button>
  </div>
</template>
