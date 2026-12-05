import type { ChatDataProjectConfig } from '../types/project'

export const projectFileCount = (project?: ChatDataProjectConfig | null): number => {
  if (!project) return 0
  if (typeof project.project_file_count === 'number') return project.project_file_count
  return (project.project_files || []).length
}
