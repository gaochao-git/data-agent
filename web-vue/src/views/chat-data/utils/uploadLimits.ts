/**
 * 会话文件上传的统一限制（消息附件上传与工作区 uploads 上传共用同一口径）。
 */
export const TEXT_FILE_TYPES = ['.txt', '.md', '.sql', '.csv', '.json', '.xml']
export const ACCEPTED_FILE_TYPES = [
  ...TEXT_FILE_TYPES,
  '.docx', '.xlsx', '.pptx', '.pdf',
  '.png', '.jpg', '.jpeg', '.webp', '.gif'
]
export const MAX_FILE_SIZE = 50 * 1024 * 1024

/** 项目文件沿用全局上传类型，并额外支持项目建模使用的 YAML。 */
export const PROJECT_FILE_TYPES = [...ACCEPTED_FILE_TYPES, '.yaml', '.yml']
export const PROJECT_TEXT_FILE_TYPES = [...TEXT_FILE_TYPES, '.yaml', '.yml']
export const PROJECT_FILE_MAX_SIZE = 20 * 1024 * 1024
export const PROJECT_FILES_MAX_SIZE = 50 * 1024 * 1024
