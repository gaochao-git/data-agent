import type { SubagentTaskStatus } from '../types'

export interface SubagentStatusMeta {
  /** 完整的 Font Awesome class，包含 solid/regular 前缀 */
  icon: string
  /** 用户可见状态文案 */
  label: string
}

/**
 * 子智能体任务状态的唯一图标/文案来源。
 *
 * 输入框胶囊、右侧面板、任务行都从这里取，避免同一状态在不同入口
 * 显示不同图标或措辞（例如 running 一处叫“执行中”、一处叫“运行中”）。
 */
export const SUBAGENT_STATUS_META: Record<SubagentTaskStatus, SubagentStatusMeta> = {
  pending: { icon: 'fa-regular fa-clock', label: '等待中' },
  running: { icon: 'fa-solid fa-spinner fa-spin', label: '运行中' },
  cancelling: { icon: 'fa-solid fa-circle-notch fa-spin', label: '取消中' },
  waiting_approval: { icon: 'fa-solid fa-user-clock', label: '待审批' },
  completed: { icon: 'fa-solid fa-check', label: '已完成' },
  failed: { icon: 'fa-solid fa-xmark', label: '失败' },
  cancelled: { icon: 'fa-solid fa-ban', label: '已取消' },
  timeout: { icon: 'fa-solid fa-hourglass-end', label: '超时' },
  interrupted: { icon: 'fa-solid fa-circle-exclamation', label: '已中断' },
  lost: { icon: 'fa-solid fa-link-slash', label: '已失联' },
}

/** 状态来自后端事件，属于信任边界；未知值给出稳定兜底而不是抛错。 */
export const subagentStatusMeta = (status: SubagentTaskStatus): SubagentStatusMeta =>
  SUBAGENT_STATUS_META[status] ?? { icon: 'fa-solid fa-circle', label: status }
