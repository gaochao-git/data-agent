export type RunStatusPopover = 'queue' | 'tasks' | 'subagents'

/**
 * 输入框上方运行态胶囊的互斥状态机。
 *
 * 打开目标弹层时直接接管；关闭事件只清自己，避免场景：
 * 点 B 时 A 的“点击外部”关闭事件晚到，把刚打开的 B 一起关掉。
 */
export const nextRunStatusPopover = (
  current: RunStatusPopover | null,
  target: RunStatusPopover,
  open: boolean,
): RunStatusPopover | null => {
  if (open) return target
  return current === target ? null : current
}
