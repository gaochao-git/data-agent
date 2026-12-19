<script setup lang="ts">
/** Archify ERD 生成的独立 HTML：放入 sandbox iframe，不进入主文档 DOM。 */
import { computed } from 'vue'

const props = defineProps({
  html: { type: String, default: '' },
})

const ARCHIFY_CSP = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src blob: data:; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">`

const COMPACT_STYLE = `<style id="knowledge-archify-compact">
/* 恢复 Archify 大标题；副标题隐藏，标题行压缩，保留工具栏。 */
.header { display: block !important; margin-bottom: 0.5rem !important; padding-right: 15.5rem !important; }
.header .subtitle { display: none !important; }
.header-row { min-height: 2.75rem !important; margin-bottom: 0 !important; align-items: center !important; }
body { padding: 0.75rem 1rem 1rem !important; display: flex; flex-direction: column; }
html, body { min-height: 100%; }
.toolbar { position: absolute !important; top: 0.75rem !important; right: 1rem !important; margin: 0 !important; }
.export-wrap { display: none !important; }
.container { display: flex; flex-direction: column; min-height: calc(100vh - 1.75rem); }
.diagram-container { display: flex; flex-direction: column; justify-content: flex-start; flex: 1 1 auto; min-height: 0; }
.diagram-container > svg { flex: 0 0 auto; }
</style>`

const srcdoc = computed(() => {
  const html = props.html || ''
  if (!html || html.includes('id="knowledge-archify-compact"')) return html
  if (html.includes('</head>')) return html.replace('</head>', `${ARCHIFY_CSP}${COMPACT_STYLE}</head>`)
  return `${ARCHIFY_CSP}${COMPACT_STYLE}${html}`
})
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
