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

/** 统一项目内相对路径（去空白、反斜杠转正斜杠），后端按同一口径校验。 */
export const normalizeProjectFilePath = (path: string): string =>
  path.trim().replace(/\\/g, '/')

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
