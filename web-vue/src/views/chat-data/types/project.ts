export type ChatDataProjectRole = 'owner' | 'admin' | 'member' | 'viewer'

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
  project_directory_count?: number
}

export interface ChatDataProject extends ChatDataProjectConfig {
  project_id: string
  project_name: string
  description: string
  owner_user_id: string
  owner_user_name: string
  role: ChatDataProjectRole | ''
  create_time: string
  update_time: string
}

export interface ChatDataProjectMember {
  project_id: string
  user_id: string
  user_name: string
  role: ChatDataProjectRole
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

export interface ChatDataProjectMemberPayload {
  user_id: string
  user_name: string
  role: ChatDataProjectRole
}
