import { PROJECT_TEXT_FILE_TYPES } from './uploadLimits'
import { IMAGE_PREVIEW_MIME } from './filePreview'

// 与后端 services/project_types.py 的二进制封装保持一致。
export const PROJECT_FILE_BINARY_PREFIX = 'data:application/octet-stream;base64,'

export const projectFileExtension = (path: string): string => {
  const extension = path.trim().split('.').pop()?.toLowerCase() || ''
  return extension ? `.${extension}` : ''
}

export const projectDirectoryImportPath = (file: File): string => {
  const relativePath = (file as File & { webkitRelativePath?: string }).webkitRelativePath
  return (relativePath || file.name).trim().replace(/\\/g, '/').replace(/^\/+/, '')
}

/** 用户可见目录名 / 智能体挂载名；后端保证 project_directory 已定名，不再回退项目名。 */
export const projectDisplayDirectory = (project: { project_directory?: string }): string =>
  project.project_directory || ''

/** 统一项目内相对路径（去空白、反斜杠转正斜杠），后端按同一口径校验。 */
export const normalizeProjectFilePath = (path: string): string =>
  path.trim().replace(/\\/g, '/')

export const projectPathBaseName = (path: string): string => {
  const normalized = normalizeProjectFilePath(path).replace(/\/+$/, '')
  return normalized.split('/').pop() || ''
}

export const projectPathParent = (path: string): string => {
  const parts = normalizeProjectFilePath(path).replace(/^\/+|\/+$/g, '').split('/').filter(Boolean)
  parts.pop()
  return parts.join('/')
}

export const joinProjectPath = (parentPath: string, childPath: string): string => {
  const parent = normalizeProjectFilePath(parentPath).replace(/^\/+|\/+$/g, '')
  const child = normalizeProjectFilePath(childPath).replace(/^\/+|\/+$/g, '')
  if (!parent) return child
  if (!child) return parent
  return `${parent}/${child}`
}

export const isProjectPathInside = (path: string, directoryPath: string): boolean => {
  const normalizedPath = normalizeProjectFilePath(path).replace(/^\/+|\/+$/g, '')
  const normalizedDirectory = normalizeProjectFilePath(directoryPath).replace(/^\/+|\/+$/g, '')
  return Boolean(
    normalizedDirectory &&
    (normalizedPath === normalizedDirectory || normalizedPath.startsWith(`${normalizedDirectory}/`))
  )
}

export const rewriteProjectPathAfterMove = (
  path: string,
  sourcePath: string,
  targetPath: string
): string => {
  if (!isProjectPathInside(path, sourcePath)) return path
  const suffix = normalizeProjectFilePath(path).slice(normalizeProjectFilePath(sourcePath).length)
  return `${normalizeProjectFilePath(targetPath)}${suffix}`
}

/** 目录/文件名称只允许单段，路径拼接由父目录负责。 */
export const validateProjectNodeName = (name: string): string => {
  const normalized = name.trim()
  if (!normalized) return '名称不能为空'
  if (normalized === '.' || normalized === '..' || normalized === '.system') return '名称不合法'
  if (/[\\/]/.test(normalized)) return '名称不能包含斜杠'
  if (/[\u0000-\u001f]/.test(normalized)) return '名称不能包含控制字符'
  return ''
}

export const isProjectTextFilePath = (path: string): boolean =>
  PROJECT_TEXT_FILE_TYPES.includes(projectFileExtension(path))

/** 允许列表内非文本后缀即按二进制处理，用于正文未加载时判断展示形态。 */
export const isProjectBinaryFilePath = (path: string): boolean => {
  const name = path.trim().split('/').pop() || ''
  return name.includes('.') && !isProjectTextFilePath(path)
}

export const isProjectBinaryContent = (content: string): boolean =>
  content.startsWith(PROJECT_FILE_BINARY_PREFIX)

export const projectFilePreviewDataUrl = (path: string, content: string): string => {
  if (!isProjectBinaryContent(content)) return ''
  const extension = projectFileExtension(path).slice(1)
  const mime = extension === 'pdf' ? 'application/pdf' : IMAGE_PREVIEW_MIME[extension]
  return mime ? content.replace(PROJECT_FILE_BINARY_PREFIX, `data:${mime};base64,`) : ''
}

export const projectFileContentBytes = (content: string): number => {
  if (!isProjectBinaryContent(content)) {
    return new TextEncoder().encode(content).length
  }
  const payload = content.slice(PROJECT_FILE_BINARY_PREFIX.length)
  try {
    return atob(payload).length
  } catch {
    return -1
  }
}

/** 与后端 `_safe_project_export_name` 同口径：保留中文，替换路径分隔符与非法字符。 */
const safeProjectExportName = (name: string): string =>
  name.trim().replace(/[\\/:*?"<>|\r\n\t]+/g, '_').trim().slice(0, 80).trim() || 'project'

/** 导出包名取项目物理目录名（与后端一致），解压后目录名即智能体挂载名。 */
export const buildProjectExportFileName = (projectDirectory: string): string =>
  `${safeProjectExportName(projectDirectory)}.zip`

const readFileBytes = (file: File): Promise<Uint8Array> =>
  new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer))
    reader.onerror = () => reject(reader.error || new Error('读取文件失败'))
    reader.readAsArrayBuffer(file)
  })

const encodeBinaryFile = async (file: File): Promise<string> => {
  const bytes = await readFileBytes(file)
  let binary = ''
  const chunkSize = 0x8000
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize))
  }
  return `${PROJECT_FILE_BINARY_PREFIX}${btoa(binary)}`
}

export const readProjectFileContent = async (file: File): Promise<string> =>
  isProjectTextFilePath(file.name)
    ? new TextDecoder().decode(await readFileBytes(file))
    : encodeBinaryFile(file)
