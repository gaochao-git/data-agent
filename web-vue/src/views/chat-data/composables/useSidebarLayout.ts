import { ref } from 'vue'

/**
 * chat-data 左侧栏布局状态（模块级共享）：
 * 对话工作区与辅助查询工作区共用同一份宽度/折叠态，切换模式不重置用户调整结果。
 */
export const sidebarWidth = ref(320)
export const isSidebarVisible = ref(true)
export const isResizingSidebar = ref(false)

export const startSidebarResize = (e: MouseEvent) => {
  e.preventDefault()
  e.stopPropagation()
  isResizingSidebar.value = true
  const startX = e.clientX
  const startWidth = sidebarWidth.value

  const onMove = (ev: MouseEvent) => {
    ev.preventDefault()
    const delta = ev.clientX - startX
    let newWidth = startWidth + delta
    newWidth = Math.max(200, Math.min(500, newWidth))
    sidebarWidth.value = newWidth
  }

  const onUp = () => {
    isResizingSidebar.value = false
    document.removeEventListener('mousemove', onMove, true)
    document.removeEventListener('mouseup', onUp, true)
  }

  document.addEventListener('mousemove', onMove, true)
  document.addEventListener('mouseup', onUp, true)
}
