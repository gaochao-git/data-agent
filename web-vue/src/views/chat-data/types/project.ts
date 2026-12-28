/** 项目文件清单项：详情接口只返回元信息，正文按单个文件拉取。 */
export interface ChatDataProjectFileEntry {
  path: string
  size: number
  update_time: string
}

/** 项目目录清单项，包含用户显式创建的空目录。 */
export interface ChatDataProjectDirectoryEntry {
  path: string
}

/** 单个项目文件正文：文本为原文，二进制为 base64 数据封装。 */
export interface ChatDataProjectFileContent {
  path: string
  content: string
  size: number
}

export interface ChatDataProjectConfig {
  plugin_names: string[]
  /** 列表接口不下发文件清单，只有详情接口返回。 */
  project_files?: ChatDataProjectFileEntry[]
  project_directories?: ChatDataProjectDirectoryEntry[]
  project_file_count: number
  /** 项目内目录数量（文件树统计），与根目录名 project_directory 无关。 */
  directory_count?: number
}

export interface ChatDataProject extends ChatDataProjectConfig {
  project_id: string
  project_name: string
  /** 用户上传的一级目录名：物理存储根与智能体挂载名。 */
  project_directory?: string
  description: string
  owner_user_id: string
  owner_user_name: string
  has_access: boolean
  /** 项目绑定的业务来源键值；空对象表示目录型项目。 */
  bindings: Record<string, string>
  /** 来源展示名（端口声明），未绑定时为空串。 */
  source_label: string
  create_time: string
  update_time: string
}

/** 业务端口声明的项目来源：后台按它渲染来源选择器与候选列表。 */
export interface ChatDataProjectSourceSpec {
  binding_key: string
  label: string
  candidates: Array<{ value: string; label: string }>
}

export interface ChatDataProjectPermission {
  project_id: string
  user_name: string
  remark_text: string
  create_by_name: string
  update_by_name: string
  create_time: string
  update_time: string
}

export interface ChatDataProjectConfigPayload {
  /** 创建时提交初始文件集合；更新时省略表示不改动已有文件（单文件改走 /files/content）。 */
  project_files?: Record<string, string>
  plugin_names: string[]
}

export interface ChatDataProjectCreatePayload extends ChatDataProjectConfigPayload {
  project_name: string
  description: string
  /**
   * 绑定的业务来源键值（键名来自 source-specs，至多一个）；非空表示来源型项目，
   * 创建时自动物化资产，且不能再提交 project_files。值可传单值或字符串数组
   * （一个来源绑定多个值，如多个数据源组）。
   */
  bindings?: Record<string, string | string[]>
}

/** 资产刷新预览：平台渲染结果与项目现有文件的差异。 */
export interface ChatDataProjectAssetDiff {
  project_id: string
  bindings: Record<string, string>
  source_label: string
  rendered_file_count: number
  counts: {
    added: number
    changed: number
    deleted: number
  }
  added: string[]
  /** 已存在且内容不同的文件，可能被人工修改，默认不覆盖。 */
  changed: string[]
  /** 平台不再生成、默认不删除的文件。 */
  deleted: string[]
  truncated: boolean
}

export interface ChatDataProjectFileChangePayload {
  path: string
  content: string
  original_path?: string
}

export interface ChatDataProjectUpdatePayload extends ChatDataProjectCreatePayload {
  file_changes?: ChatDataProjectFileChangePayload[]
  delete_paths?: string[]
}

/** 来源绑定变更时，后端在同一次更新里完成的资产同步结果。 */
export interface ChatDataProjectAssetSync {
  added: number
  changed: number
  deleted: number
  /** 同步失败时的可读原因；存在即表示绑定已保存但文件未同步。 */
  error?: string
}

/** 更新项目响应：仅绑定值有增删时携带 asset_sync。 */
export interface ChatDataProjectUpdateResult extends ChatDataProject {
  asset_sync?: ChatDataProjectAssetSync
}

export interface ChatDataProjectPermissionPayload {
  user_name: string
  /** 成员备注，可选。 */
  remark_text?: string
}
