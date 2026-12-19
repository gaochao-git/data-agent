<script setup lang="ts">
/** LLM 生成的 HTML 视图：只放进 sandbox iframe，不进入主文档 DOM。 */
import { computed } from 'vue'

const props = defineProps({
  html: { type: String, default: '' },
})

const HTML_VIEW_STYLES = `
:root { color-scheme: light; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: #fbf6ec; }
body {
  padding: 16px 18px;
  color: #4c3a27;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  font-size: 13px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}
h1, h2, h3, h4 { margin: 14px 0 8px; color: #3f3429; line-height: 1.4; }
h1 { font-size: 20px; }
h2 { font-size: 17px; }
h3 { font-size: 15px; }
h4 { font-size: 14px; }
p { margin: 0 0 10px; }
ul, ol { margin: 6px 0 12px; padding-left: 22px; }
li { margin: 3px 0; }
table { width: 100%; margin: 10px 0; border-collapse: collapse; }
th, td {
  padding: 7px 9px;
  border: 1px solid #dccbb4;
  text-align: left;
  vertical-align: top;
  overflow-wrap: anywhere;
}
th { background: #f3e8d7; color: #4c3a27; font-weight: 600; }
blockquote {
  margin: 10px 0;
  padding: 6px 12px;
  border-left: 3px solid #b99a72;
  background: #fffaf0;
  color: #7d6850;
}
code { padding: 1px 5px; border-radius: 4px; background: #f1e7d7; color: #7c4c20; }
pre { padding: 12px; overflow: auto; border: 1px solid #e2d3bd; border-radius: 8px; background: #f8f1e6; }
pre code { padding: 0; background: transparent; }
hr { margin: 14px 0; border: 0; border-top: 1px solid #e5d8c5; }
details { margin: 8px 0; }
summary { cursor: default; font-weight: 600; }
`

const srcdoc = computed(() => {
  const content = props.html || ''
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>${HTML_VIEW_STYLES}</style>
</head>
<body>${content}</body>
</html>`
})
</script>

<template>
  <iframe
    :srcdoc="srcdoc"
    sandbox=""
    referrerpolicy="no-referrer"
    class="min-h-0 min-w-0 w-full flex-1 border-0 bg-[#fbf6ec]"
    title="AI HTML 视图"
    data-testid="knowledge-html-view"
  ></iframe>
</template>
