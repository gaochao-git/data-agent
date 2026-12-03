import type {
  ChatDataProjectConfig,
  ChatDataProjectRole
} from '../types/project'

export const PROJECT_ROLE_OPTIONS: Array<{ value: ChatDataProjectRole; label: string }> = [
  { value: 'owner', label: '所有者' },
  { value: 'admin', label: '管理员' },
  { value: 'member', label: '成员' },
  { value: 'viewer', label: '只读成员' }
]

const labelOf = <T extends string>(options: Array<{ value: T; label: string }>, value: T): string =>
  options.find(item => item.value === value)?.label || value

export const projectRoleLabel = (value: ChatDataProjectRole | ''): string =>
  value ? labelOf(PROJECT_ROLE_OPTIONS, value) : '非成员'

export const projectFileCount = (project?: ChatDataProjectConfig | null): number => {
  if (!project) return 0
  if (typeof project.project_file_count === 'number') return project.project_file_count
  return Object.keys(project.project_files || {}).length
}
