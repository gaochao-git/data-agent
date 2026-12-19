/** 文档上传预览的统一展示状态（只描述“要显示什么”，不负责上传/读取）。 */
export type DocumentPreviewKind =
  | 'loading'
  | 'empty'
  | 'error'
  | 'text'
  | 'markdown'
  | 'code'
  | 'html'
  | 'mermaid'
  | 'image'
  | 'pdf'
  | 'office'
  | 'binary'

export interface DocumentPreviewState {
  kind: DocumentPreviewKind
  text?: string
  url?: string
  html?: string
  message?: string
  truncated?: boolean
  language?: string
  filePath?: string
  fileName?: string
}
