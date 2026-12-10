import { describe, expect, it } from 'vitest'
import {
  PROJECT_FILE_BINARY_PREFIX,
  buildProjectExportFileName,
  isProjectBinaryContent,
  isProjectBinaryFilePath,
  isProjectPathInside,
  isProjectTextFilePath,
  joinProjectPath,
  normalizeProjectFilePath,
  projectPathBaseName,
  projectFileContentBytes,
  projectDirectoryImportPath,
  projectDisplayDirectory,
  projectFilePreviewDataUrl,
  projectPathParent,
  readProjectFileContent,
  rewriteProjectPathAfterMove,
  validateProjectNodeName
} from '../projectFiles'

describe('projectFiles', () => {
  it('normalizes project relative paths before comparing with the server side', () => {
    expect(normalizeProjectFilePath('  context\\rules.md ')).toBe('context/rules.md')
    expect(normalizeProjectFilePath('AGENTS.md')).toBe('AGENTS.md')
  })

  it('builds and rewrites project paths for directory moves', () => {
    expect(projectPathBaseName('docs/rules.md')).toBe('rules.md')
    expect(projectPathParent('docs/regulations/rules.md')).toBe('docs/regulations')
    expect(joinProjectPath('docs', 'rules.md')).toBe('docs/rules.md')
    expect(joinProjectPath('', 'docs')).toBe('docs')
    expect(isProjectPathInside('docs/rules.md', 'docs')).toBe(true)
    expect(isProjectPathInside('docs2/rules.md', 'docs')).toBe(false)
    expect(rewriteProjectPathAfterMove('docs/rules.md', 'docs', 'archive/docs')).toBe(
      'archive/docs/rules.md'
    )
  })

  it('validates single-segment project node names', () => {
    expect(validateProjectNodeName('')).toBe('名称不能为空')
    expect(validateProjectNodeName('a/b')).toBe('名称不能包含斜杠')
    expect(validateProjectNodeName('.system')).toBe('名称不合法')
    expect(validateProjectNodeName('业务规则')).toBe('')
  })

  it('treats non-text allowed extensions as binary before content is loaded', () => {
    expect(isProjectBinaryFilePath('references/regulation.pdf')).toBe(true)
    expect(isProjectBinaryFilePath('AGENTS.md')).toBe(false)
    expect(isProjectBinaryFilePath('no-extension')).toBe(false)
  })

  it('distinguishes text project files from document and image files', () => {
    expect(isProjectTextFilePath('AGENTS.md')).toBe(true)
    expect(isProjectTextFilePath('ontology/model.yaml')).toBe(true)
    expect(isProjectTextFilePath('references/regulations.pdf')).toBe(false)
    expect(isProjectTextFilePath('assets/chart.png')).toBe(false)
  })

  it('keeps the selected directory in imported relative paths', () => {
    const file = new File(['hello'], 'notes.md')
    Object.defineProperty(file, 'webkitRelativePath', {
      value: '业务资料/context/notes.md'
    })
    expect(projectDirectoryImportPath(file)).toBe('业务资料/context/notes.md')
  })

  it('measures decoded binary bytes instead of base64 payload length', () => {
    const content = `${PROJECT_FILE_BINARY_PREFIX}${btoa('pdf-content')}`
    expect(isProjectBinaryContent(content)).toBe(true)
    expect(projectFileContentBytes(content)).toBe('pdf-content'.length)
  })

  it('builds browser data URLs for project images and PDFs', () => {
    const imageContent = `${PROJECT_FILE_BINARY_PREFIX}${btoa('image-content')}`
    const pdfContent = `${PROJECT_FILE_BINARY_PREFIX}${btoa('pdf-content')}`

    expect(projectFilePreviewDataUrl('assets/chart.png', imageContent)).toBe(
      `data:image/png;base64,${btoa('image-content')}`
    )
    expect(projectFilePreviewDataUrl('references/regulation.pdf', pdfContent)).toBe(
      `data:application/pdf;base64,${btoa('pdf-content')}`
    )
    expect(projectFilePreviewDataUrl('AGENTS.md', 'rules')).toBe('')
    expect(projectFilePreviewDataUrl('report.docx', imageContent)).toBe('')
  })

  it('names the export zip with the filesystem-safe project directory', () => {
    expect(buildProjectExportFileName('QA_大重构_文件管理')).toBe('QA_大重构_文件管理.zip')
    expect(buildProjectExportFileName(' a/b:c?d ')).toBe('a_b_c_d.zip')
    expect(buildProjectExportFileName('   ')).toBe('project.zip')
  })

  it('resolves the visible project directory without falling back to the name', () => {
    const legacy = { project_directory: '', project_name: '语义' }
    expect(projectDisplayDirectory({ project_directory: 'semantic' })).toBe('semantic')
    expect(projectDisplayDirectory(legacy)).toBe('')
    expect(projectDisplayDirectory({})).toBe('')
  })

  it('reads multiple document families into the shared project file envelope', async () => {
    const textContent = await readProjectFileContent(new File(['hello'], 'notes.md'))
    const binaryContent = await readProjectFileContent(
      new File([new Uint8Array([1, 2, 3])], 'report.pdf')
    )

    expect(textContent).toBe('hello')
    expect(isProjectBinaryContent(binaryContent)).toBe(true)
    expect(projectFileContentBytes(binaryContent)).toBe(3)
  })
})
