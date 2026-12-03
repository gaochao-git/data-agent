export type ChatDataProjectRole = 'owner' | 'admin' | 'member' | 'viewer'

export interface ChatDataProjectConfig {
  plugin_names: string[]
  project_files: Record<string, string>
  project_file_count: number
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
  project_files: Record<string, string>
  plugin_names: string[]
}

export interface ChatDataProjectCreatePayload extends ChatDataProjectConfigPayload {
  project_name: string
  description: string
}

export interface ChatDataProjectMemberPayload {
  user_id: string
  user_name: string
  role: ChatDataProjectRole
}
