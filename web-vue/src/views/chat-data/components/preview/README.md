# DocumentPreviewBody

文档上传预览的统一展示内核。它只负责“拿到标准化状态后怎么显示”，**不负责上传、权限、接口和缓存**；
各业务域仍保留自己的加载器（workspace / project / skill / knowledge）。

```ts
interface DocumentPreviewState {
  kind: 'loading' | 'empty' | 'error' | 'text' | 'markdown' | 'code'
      | 'html' | 'mermaid' | 'image' | 'pdf' | 'office' | 'binary'
  text?: string
  url?: string
  html?: string
  message?: string
  truncated?: boolean
  language?: string
  filePath?: string
  fileName?: string
}
```

- 统一 loading/error/empty、Markdown/Code、Mermaid/HTML、图片、PDF iframe 和 Office preview
- Office 复用 `OfficePreviewFrame`；可通过 props 透传划选标注开关、草稿、全屏，并转发 `office-add` / `update:officeDraftText`
- 文件类型分类仍统一由 `utils/filePreview.ts` 的 `getPreviewFileKind` 提供
- 当前使用方：`FilePreviewTab`（对话工作区）、`ProjectAdminPanel`、`SkillManager`、`KnowledgeRawPreview`（raw 详情 + Wiki 原文）
