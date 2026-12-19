<script setup lang="ts">
/** Archify ERD 生成的独立 HTML：放入 sandbox iframe，不进入主文档 DOM。 */
import { computed } from 'vue'

const props = defineProps({
  html: { type: String, default: '' },
})

const srcdoc = computed(() => props.html || '')
</script>

<template>
  <iframe
    :srcdoc="srcdoc"
    sandbox="allow-scripts"
    referrerpolicy="no-referrer"
    class="min-h-0 min-w-0 w-full flex-1 border-0 bg-white"
    title="Archify ER 图"
    data-testid="knowledge-archify-erd-view"
  ></iframe>
</template>
