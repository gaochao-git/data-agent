<script setup lang="ts">
/**
 * 纯对话页预览：只渲染智能问数对话工作区，不包含查询/看板等 tab。
 * 用于验证 ChatDataConversation 被其他页面独立导入时的效果。
 */
import ChatDataConversation from '../components/conversation/ChatDataConversation.vue'
</script>

<template>
  <div class="h-full min-h-0 overflow-hidden rounded-2xl bg-white">
    <ChatDataConversation class="h-full" />
  </div>
</template>
