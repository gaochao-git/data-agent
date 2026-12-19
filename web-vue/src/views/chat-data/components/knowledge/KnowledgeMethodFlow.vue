<script setup lang="ts">
/** 知识库原理：用 HTML/CSS 画主链路、数据来源和派生关系。 */
const emit = defineEmits(['back'])
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-auto rounded-2xl border border-slate-200 bg-white" data-testid="knowledge-principle-page">
    <div class="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-5 py-4">
      <div>
        <h1 class="text-[16px] font-semibold text-slate-800">知识库原理</h1>
        <p class="mt-1 text-[12px] text-slate-500">原始资料是证据，Wiki 是唯一权威知识层，图谱和其他视图都是从 Wiki 派生的。</p>
      </div>
      <button type="button" class="shrink-0 rounded-lg border border-slate-200 px-3 py-1.5 text-[12px] text-slate-600 hover:border-sky-300 hover:text-sky-700" data-testid="knowledge-principle-back" @click="emit('back')">
        ← 返回知识库
      </button>
    </div>

    <div class="space-y-5 p-5">
      <section class="rounded-2xl border border-sky-100 bg-gradient-to-br from-sky-50 to-white p-4" data-testid="knowledge-principle-main-flow">
        <div class="flex items-center gap-2">
          <span class="rounded-md bg-sky-100 px-2 py-0.5 text-[11px] font-medium text-sky-700">主链路</span>
          <h2 class="text-[13px] font-semibold text-slate-700">一份 raw → 可审核的 LLM Wiki</h2>
        </div>

        <div class="mt-3 overflow-x-auto pb-1">
          <div class="grid min-w-[980px] grid-cols-[minmax(190px,1fr)_28px_minmax(190px,1fr)_28px_minmax(190px,1fr)_28px_minmax(190px,1fr)] items-stretch">
            <div class="flex flex-col rounded-xl border border-sky-200 bg-white p-3">
              <span class="text-[10px] font-medium text-slate-400">01 · 用户提供</span>
              <div class="mt-2 flex items-center gap-2 text-[13px] font-semibold text-slate-700"><span class="flex h-7 w-7 items-center justify-center rounded-lg bg-sky-50 text-sky-600"><i class="fa-solid fa-folder-open text-[12px]" aria-hidden="true"></i></span>raw 原始资料</div>
              <ul class="mt-2 space-y-1 text-[11px] leading-5 text-slate-500">
                <li>文档 / 代码 / 表结构 / 照片</li>
                <li>原文件不改写，保留哈希</li>
                <li>视频第一版暂不支持</li>
              </ul>
            </div>
            <div class="flex items-center justify-center text-xl text-sky-400" aria-hidden="true">→</div>
            <div class="flex flex-col rounded-xl border border-indigo-200 bg-white p-3">
              <span class="text-[10px] font-medium text-slate-400">02 · 我们的代码</span>
              <div class="mt-2 flex items-center gap-2 text-[13px] font-semibold text-slate-700"><span class="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600"><i class="fa-solid fa-file-lines text-[12px]" aria-hidden="true"></i></span>解析证据</div>
              <ul class="mt-2 space-y-1 text-[11px] leading-5 text-slate-500">
                <li>文档 → Markdown / 文本</li>
                <li>代码、表结构 → 文本证据</li>
                <li>照片 → 视觉模型</li>
                <li>扫描 PDF → 视觉转写</li>
              </ul>
            </div>
            <div class="flex items-center justify-center text-xl text-indigo-400" aria-hidden="true">→</div>
            <div class="flex flex-col rounded-xl border border-violet-200 bg-white p-3">
              <span class="text-[10px] font-medium text-slate-400">03 · 大模型</span>
              <div class="mt-2 flex items-center gap-2 text-[13px] font-semibold text-slate-700"><span class="flex h-7 w-7 items-center justify-center rounded-lg bg-violet-50 text-violet-600"><i class="fa-solid fa-wand-magic-sparkles text-[12px]" aria-hidden="true"></i></span>LLM 编译</div>
              <ul class="mt-2 space-y-1 text-[11px] leading-5 text-slate-500">
                <li>1 篇《资料》摘要</li>
                <li>3–6 篇主题词条</li>
                <li>结构化 JSON + 引用证据</li>
                <li>不生成 Community / god node 页</li>
              </ul>
            </div>
            <div class="flex items-center justify-center text-xl text-violet-400" aria-hidden="true">→</div>
            <div class="flex flex-col rounded-xl border border-emerald-200 bg-white p-3">
              <span class="text-[10px] font-medium text-slate-400">04 · 我们的代码</span>
              <div class="mt-2 flex items-center gap-2 text-[13px] font-semibold text-slate-700"><span class="flex h-7 w-7 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600"><i class="fa-solid fa-circle-check text-[12px]" aria-hidden="true"></i></span>校验并落库</div>
              <ul class="mt-2 space-y-1 text-[11px] leading-5 text-slate-500">
                <li>引用必须能在原文找到</li>
                <li>写 source_ids / wiki_type / summary</li>
                <li>status = draft</li>
                <li>维护 index.md / log.md</li>
              </ul>
            </div>
          </div>
        </div>

        <div class="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
          <span class="rounded-full bg-white px-2 py-0.5 shadow-sm">草稿</span>
          <span>→</span>
          <span class="rounded-full bg-white px-2 py-0.5 shadow-sm">修改 / 审核</span>
          <span>→</span>
          <span class="rounded-full bg-white px-2 py-0.5 shadow-sm">已审核 Wiki（唯一权威知识层）</span>
        </div>
      </section>

      <section class="grid gap-4 xl:grid-cols-3">
        <div class="rounded-2xl border border-violet-100 bg-violet-50/50 p-4">
          <h2 class="text-[13px] font-semibold text-violet-800">大模型做什么</h2>
          <ul class="mt-2 space-y-1 text-[11px] leading-5 text-slate-600">
            <li>根据我们给的 prompt 读证据</li>
            <li>写摘要、主题标题、正文和证据句</li>
            <li>整理待确认的 warning</li>
            <li>本体提取、问答也是 LLM（后续阶段）</li>
          </ul>
        </div>
        <div class="rounded-2xl border border-amber-100 bg-amber-50/50 p-4">
          <h2 class="text-[13px] font-semibold text-amber-800">Graphify 做什么</h2>
          <ul class="mt-2 space-y-1 text-[11px] leading-5 text-slate-600">
            <li>extract：实体 / 关系 / 社区发现</li>
            <li>读 graphify-out/graph.json 展示 Graphify 概念图</li>
            <li>旧的 Community / god node / index 页仍由 Graphify 产出</li>
            <li>旧页面不再作为主 Wiki；主 Wiki 由 LLM Wiki 编译产出</li>
          </ul>
        </div>
        <div class="rounded-2xl border border-emerald-100 bg-emerald-50/50 p-4">
          <h2 class="text-[13px] font-semibold text-emerald-800">我们的代码做什么</h2>
          <ul class="mt-2 space-y-1 text-[11px] leading-5 text-slate-600">
            <li>存 raw、解析文件、拼 prompt</li>
            <li>校验 JSON、引用、source_ids、同名冲突</li>
            <li>草稿 / 审核 / 人工修改保护</li>
            <li>索引日志、引用双链图、所有界面</li>
          </ul>
        </div>
      </section>

      <section class="rounded-2xl border border-slate-200 bg-slate-50/60 p-4" data-testid="knowledge-principle-derived">
        <h2 class="text-[13px] font-semibold text-slate-700">Wiki 之后的派生关系</h2>
        <div class="mt-3 grid gap-2 md:grid-cols-[minmax(0,1fr)_24px_minmax(0,1fr)_24px_minmax(0,1fr)] md:items-stretch">
          <div class="flex flex-col justify-center rounded-xl border border-emerald-200 bg-white p-3 text-center text-[12px] font-medium text-slate-700">已审核 Wiki<br/><span class="mt-1 text-[11px] font-normal text-slate-400">source_ids + [[双链]]</span></div>
          <div class="flex items-center justify-center text-lg text-slate-300" aria-hidden="true">→</div>
          <div class="flex flex-col justify-center rounded-xl border border-sky-200 bg-white p-3 text-center text-[12px] font-medium text-slate-700">引用 / 双链图<br/><span class="mt-1 text-[11px] font-normal text-slate-400">我们的代码实时派生</span></div>
          <div class="flex items-center justify-center text-lg text-slate-300" aria-hidden="true">→</div>
          <div class="flex flex-col justify-center rounded-xl border border-dashed border-slate-300 bg-white p-3 text-center text-[12px] font-medium text-slate-500">智能问答 · 本体 TTL<br/><span class="mt-1 text-[11px] font-normal text-slate-400">后续阶段</span></div>
        </div>
        <p class="mt-3 text-[11px] leading-5 text-slate-500">图谱不是另一份知识源：引用图来自 Wiki 的 source_ids 和双链，Graphify 概念图来自 graphify-out/graph.json。两者都不能反写 Wiki。</p>
      </section>
    </div>
  </div>
</template>
