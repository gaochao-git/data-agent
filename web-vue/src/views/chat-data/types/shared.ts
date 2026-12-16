/**
 * 跨域共享类型：HTTP 响应与会话/业务展示共同引用的结果载荷。
 * 只依赖 chartTypes；agent 与 chatdata 两侧均可依赖本文件。
 */
import type { ChartType } from '../chartTypes'

// API 响应
export interface ApiResponse<T> {
  status: 'success' | 'error'
  msg: string
  code: number
  data: T
}

export interface DashboardSpecPayload {
  dashboard_spec: Record<string, unknown>
  validation_warnings?: string[]
  writable_card_count?: number
  datasource_id?: string | null
  conversation_id?: string | null
}

// 语义参数（从查询工具入参的 dsl 提取）
export interface SemanticParams {
  metrics?: string[]
  // dimensions 可以是字符串或对象（带 time_grain）
  dimensions?: Array<string | { name: string; time_grain?: string; [key: string]: unknown }>
  // filters 格式：{ dimension, operator, value } 或树形结构 { and: [...] } / { or: [...] }
  filters?: Array<{
    dimension?: string
    operator?: string
    value?: unknown
    and?: unknown[]
    or?: unknown[]
    [key: string]: unknown
  }>
  having?: Array<{ metric: string; operator: string; value: unknown }>
  order_by?: Array<{ field: string; direction: string }>
  limit?: number
  offset?: number
}

// 图表推荐配置
export interface VisualizationConfig {
  type: ChartType
  x_field?: string
  y_field?: string
}
