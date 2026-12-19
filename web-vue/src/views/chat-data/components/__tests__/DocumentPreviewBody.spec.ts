import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import DocumentPreviewBody from '../preview/DocumentPreviewBody.vue'
import OfficePreviewFrame from '../conversation/OfficePreviewFrame.vue'
import MarkdownFilePreview from '../conversation/MarkdownFilePreview.vue'

describe('DocumentPreviewBody 共享文档预览', () => {
  it('loading / error 使用统一状态文案', async () => {
    const loading = mount(DocumentPreviewBody, { props: { state: { kind: 'loading', message: '文件加载中...' } } })
    expect(loading.text()).toContain('文件加载中...')
    const error = mount(DocumentPreviewBody, { props: { state: { kind: 'error', message: '文件加载失败' } } })
    expect(error.text()).toContain('文件加载失败')
  })

  it('Markdown / Code 透传内容和语言', async () => {
    const markdown = mount(DocumentPreviewBody, { props: { state: { kind: 'markdown', text: '# 标题' } } })
    expect(markdown.findComponent(MarkdownFilePreview).props('content')).toBe('# 标题')
    const code = mount(DocumentPreviewBody, {
      props: { state: { kind: 'code', text: 'a: 1', language: 'yaml' } },
      global: { stubs: { CodeFilePreview: { props: ['content', 'language'], template: '<div data-testid="code-stub">{{ language }}</div>' } } },
    })
    expect(code.find('[data-testid="code-stub"]').text()).toBe('yaml')
  })

  it('图片 / PDF 透传 url，PDF 使用可配置 title', async () => {
    const image = mount(DocumentPreviewBody, { props: { state: { kind: 'image', url: 'blob:image', fileName: 'a.png' } } })
    expect(image.find('img').attributes('src')).toBe('blob:image')
    const pdf = mount(DocumentPreviewBody, { props: { state: { kind: 'pdf', url: 'blob:pdf' }, pdfTitle: '原始资料 PDF 预览' } })
    expect(pdf.find('iframe').attributes('src')).toBe('blob:pdf')
    expect(pdf.find('iframe').attributes('title')).toBe('原始资料 PDF 预览')
  })

  it('Office 透传 html/file 信息并转发标注开关与草稿', async () => {
    const office = mount(DocumentPreviewBody, {
      props: {
        state: { kind: 'office', html: '<p>ok</p>', filePath: 'a.docx', fileName: 'a.docx' },
        officeAnnotationsEnabled: true,
        officeDraftText: '引用草稿',
        officeFullscreen: true,
      },
    })
    const frame = office.findComponent(OfficePreviewFrame)
    expect(frame.props('html')).toBe('<p>ok</p>')
    expect(frame.props('annotationsEnabled')).toBe(true)
    expect(frame.props('draftText')).toBe('引用草稿')
    expect(frame.props('fullscreen')).toBe(true)
  })

  it('Office 标注事件与草稿更新会原样转发', async () => {
    const office = mount(DocumentPreviewBody, {
      props: {
        state: { kind: 'office', html: '<p>ok</p>', filePath: 'a.docx', fileName: 'a.docx' },
        officeAnnotationsEnabled: true,
      },
    })
    const frame = office.findComponent(OfficePreviewFrame)
    frame.vm.$emit('add', { docPath: '/body/p[1]', quote: '引用', comment: '说明' })
    frame.vm.$emit('update:draftText', '更新后的草稿')
    await nextTick()
    expect(office.emitted('office-add')?.[0]?.[0]).toEqual({ docPath: '/body/p[1]', quote: '引用', comment: '说明' })
    expect(office.emitted('update:officeDraftText')?.[0]?.[0]).toBe('更新后的草稿')
  })

  it('binary 下载链接带文件名', async () => {
    const binary = mount(DocumentPreviewBody, { props: { state: { kind: 'binary', url: 'blob:file', fileName: 'data.bin' } } })
    const link = binary.find('a')
    expect(link.attributes('href')).toBe('blob:file')
    expect(link.attributes('download')).toBe('data.bin')
  })
})
