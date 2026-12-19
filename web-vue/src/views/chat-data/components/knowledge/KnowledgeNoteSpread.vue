<script setup lang="ts">
/** 打开的笔记：左右纸页 + 中缝装订环的共用外壳。 */
</script>

<template>
  <div class="knowledge-note-spread relative min-h-0 flex-1 overflow-hidden">
    <div class="grid h-full min-h-0 grid-cols-1 md:grid-cols-[minmax(0,1fr)_56px_minmax(0,1fr)]">
      <section class="knowledge-note-page knowledge-note-page-left flex min-w-0 flex-col md:min-h-0 md:overflow-hidden">
        <slot name="left" />
      </section>
      <div class="knowledge-note-gutter hidden md:block" aria-hidden="true"></div>
      <section class="knowledge-note-page knowledge-note-page-right flex min-w-0 flex-col md:min-h-0 md:overflow-hidden">
        <slot name="right" />
      </section>
    </div>
    <div class="knowledge-note-spine hidden md:flex" aria-hidden="true">
      <span v-for="index in 7" :key="index" class="knowledge-note-ring"></span>
    </div>
  </div>
</template>

<style scoped>
.knowledge-note-spread {
  border: 1px solid #d6c5ac;
  border-radius: 16px;
  background: #e7dac5;
  box-shadow: 0 18px 38px rgba(80, 58, 24, 0.14), inset 0 0 0 1px rgba(255, 255, 255, 0.5);
}
.knowledge-note-page {
  position: relative;
  background-color: #f7f0e4;
}
.knowledge-note-page-left {
  border-radius: 15px 0 0 15px;
}
.knowledge-note-page-right {
  border-radius: 0 15px 15px 0;
}
.knowledge-note-page-left::after,
.knowledge-note-page-right::after {
  position: absolute;
  inset: 0;
  z-index: 1;
  content: '';
  pointer-events: none;
}
.knowledge-note-page-left::after {
  background: linear-gradient(
    to right,
    rgba(255, 255, 255, 0.3),
    transparent 18%,
    transparent 64%,
    rgba(96, 70, 35, 0.08) 95%,
    rgba(73, 53, 29, 0.24) 100%
  );
}
.knowledge-note-page-right::after {
  background: linear-gradient(
    to right,
    rgba(73, 53, 29, 0.24),
    rgba(96, 70, 35, 0.08) 5%,
    transparent 36%,
    transparent 82%,
    rgba(255, 255, 255, 0.3) 100%
  );
}
.knowledge-note-spine {
  position: absolute;
  z-index: 2;
  top: 0;
  bottom: 0;
  left: 50%;
  width: 44px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 26px;
  transform: translateX(-50%);
  pointer-events: none;
}
.knowledge-note-spine::before {
  position: absolute;
  top: 0;
  bottom: 0;
  left: 50%;
  width: 28px;
  content: '';
  transform: translateX(-50%);
  background: linear-gradient(
    90deg,
    transparent,
    rgba(79, 59, 33, 0.14) 22%,
    rgba(255, 252, 243, 0.72) 50%,
    rgba(79, 59, 33, 0.16) 78%,
    transparent
  );
}
.knowledge-note-ring {
  position: relative;
  z-index: 1;
  display: block;
  width: 32px;
  height: 11px;
  border: 1px solid #9e927e;
  border-radius: 999px;
  background: linear-gradient(180deg, #fbf7ef 0%, #d5caba 35%, #9d927f 62%, #f1eadf 100%);
  box-shadow: 0 1px 2px rgba(60, 45, 24, 0.32), inset 0 0 2px #fff;
}
</style>
