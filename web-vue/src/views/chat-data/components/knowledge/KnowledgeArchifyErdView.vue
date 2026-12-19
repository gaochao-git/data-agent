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
.diagram-container { scroll-behavior: auto !important; }
.diagram-container.is-knowledge-panning { cursor: grabbing !important; user-select: none; }
@media (max-width: 720px) { .diagram-container[data-wide-diagram="true"] { cursor: grab; } }
</style>`

const ARCHIFY_PAN_SCRIPT = `<script id="knowledge-archify-pan">
(function () {
  var container = document.querySelector('.diagram-container');
  var svg = container && container.querySelector(':scope > svg');
  if (!container || !svg) return;
  var drag = null;
  var suppressClick = false;
  function canStart(event) {
    if (event.pointerType === 'touch' || event.button !== 0) return false;
    if (window.innerWidth > 720 || !container.hasAttribute('data-wide-diagram')) return false;
    if (container.scrollWidth <= container.clientWidth + 1) return false;
    if (event.target && event.target.closest && event.target.closest('.diagram-nav, .diagram-guide, .node-finder, .overview-map, .focus-chip, .route-probe, .semantic-lens, .node-outline, button, a, input, select, textarea, [contenteditable="true"]')) return false;
    var transform = getComputedStyle(svg).transform || 'none';
    if (transform !== 'none') {
      var match = transform.match(/^matrix\(([^)]+)\)$/);
      if (!match || Math.abs(Number(match[1].split(',')[0]) - 1) > 0.01) return false;
    }
    return true;
  }
  function end(event) {
    if (!drag) return;
    var moved = drag.moved;
    try { container.releasePointerCapture(drag.id); } catch (_) {}
    drag = null;
    container.classList.remove('is-knowledge-panning');
    if (moved) {
      suppressClick = true;
      setTimeout(function () { suppressClick = false; }, 0);
    }
  }
  container.addEventListener('pointerdown', function (event) {
    if (!canStart(event)) return;
    drag = { id: event.pointerId, x: event.clientX, left: container.scrollLeft, moved: false };
    container.classList.add('is-knowledge-panning');
    try { container.setPointerCapture(event.pointerId); } catch (_) {}
    event.preventDefault();
  }, true);
  container.addEventListener('pointermove', function (event) {
    if (!drag || event.pointerId !== drag.id) return;
    var dx = event.clientX - drag.x;
    if (!drag.moved && Math.abs(dx) <= 3) return;
    drag.moved = true;
    container.scrollLeft = drag.left - dx;
    event.preventDefault();
  }, true);
  container.addEventListener('pointerup', end, true);
  container.addEventListener('pointercancel', end, true);
  container.addEventListener('click', function (event) {
    if (!suppressClick) return;
    suppressClick = false;
    event.preventDefault();
    event.stopPropagation();
  }, true);
})();
<${'/script'}>`

const srcdoc = computed(() => {
  const html = props.html || ''
  if (!html || html.includes('id="knowledge-archify-compact"')) return html
  let withHead = `${ARCHIFY_CSP}${COMPACT_STYLE}${html}`
  if (html.includes('</head>')) withHead = html.replace('</head>', `${ARCHIFY_CSP}${COMPACT_STYLE}</head>`)
  if (withHead.includes('</body>')) return withHead.replace('</body>', `${ARCHIFY_PAN_SCRIPT}</body>`)
  return `${withHead}${ARCHIFY_PAN_SCRIPT}`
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
