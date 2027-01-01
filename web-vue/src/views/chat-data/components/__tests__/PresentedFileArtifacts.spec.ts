import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import PresentedFileArtifacts from '../conversation/PresentedFileArtifacts.vue'

const makeArtifacts = (count: number) =>
  Array.from({ length: count }, (_, index) => ({
    path: `outputs/model_${index}.yaml`,
    name: `model_${index}.yaml`,
    artifactType: 'yaml' as const,
  }))

const visibleRows = (wrapper: ReturnType<typeof mount>) => wrapper.findAll('[data-artifact-path]')

describe('PresentedFileArtifacts', () => {
  it('超过 3 个时默认只展示前 3 个，并提示展开全部', () => {
    const artifacts = makeArtifacts(18)
    const wrapper = mount(PresentedFileArtifacts, { props: { artifacts } })

    expect(visibleRows(wrapper)).toHaveLength(3)
    expect(wrapper.find('[data-artifact-toggle="true"]').text()).toContain('展开全部 18 个文件')
  })

  it('展开后展示全部并限高滚动，再点收起回到 3 个', async () => {
    const wrapper = mount(PresentedFileArtifacts, { props: { artifacts: makeArtifacts(18) } })
    const toggle = wrapper.find('[data-artifact-toggle="true"]')

    await toggle.trigger('click')

    expect(visibleRows(wrapper)).toHaveLength(18)
    expect(toggle.text()).toContain('收起')
    const scrollContainer = wrapper.find('.overscroll-contain')
    expect(scrollContainer.exists()).toBe(true)
    expect(scrollContainer.classes()).toContain('overflow-y-auto')

    await toggle.trigger('click')

    expect(visibleRows(wrapper)).toHaveLength(3)
    expect(toggle.text()).toContain('展开全部 18 个文件')
  })

  it('不超过 3 个时不出现展开按钮', () => {
    const wrapper = mount(PresentedFileArtifacts, { props: { artifacts: makeArtifacts(3) } })

    expect(visibleRows(wrapper)).toHaveLength(3)
    expect(wrapper.find('[data-artifact-toggle="true"]').exists()).toBe(false)
  })

  it('展示文件并透传预览与下载事件', async () => {
    const artifacts = [
      { path: 'outputs/report.docx', name: 'report.docx', artifactType: 'document' as const },
      { path: 'outputs/data.xlsx', name: 'data.xlsx', artifactType: 'spreadsheet' as const },
      { path: 'outputs/model.yaml', name: 'model.yaml', artifactType: 'yaml' as const },
    ]
    const wrapper = mount(PresentedFileArtifacts, { props: { artifacts } })

    expect(wrapper.text()).toContain('report.docx')
    expect(wrapper.text()).toContain('data.xlsx')
    expect(wrapper.text()).toContain('model.yaml')

    await wrapper.find('[data-artifact-preview-area="true"]').trigger('click')
    await wrapper.find('[data-artifact-action="download"]').trigger('click')

    expect(wrapper.emitted('preview')?.[0]).toEqual([artifacts[0]])
    expect(wrapper.emitted('download')?.[0]).toEqual([artifacts[0]])
  })

  it('整个文件卡片可点击预览，预览按钮不再单独保留', async () => {
    const artifacts = [
      { path: 'outputs/report.docx', name: 'report.docx', artifactType: 'document' as const },
      { path: 'outputs/model.yaml', name: 'model.yaml', artifactType: 'yaml' as const },
    ]
    const wrapper = mount(PresentedFileArtifacts, { props: { artifacts } })
    const previewAreas = wrapper.findAll('[data-artifact-preview-area="true"]')

    expect(previewAreas).toHaveLength(2)
    expect(previewAreas[1]!.element.tagName).toBe('BUTTON')
    expect(wrapper.find('[data-artifact-action="preview"]').exists()).toBe(false)

    await previewAreas[1]!.trigger('click')

    expect(wrapper.emitted('preview')?.[0]).toEqual([artifacts[1]])
  })

  it('所有文件类型都不展示类型副标题', () => {
    const artifacts = [
      { path: 'outputs/数据库发展史.md', name: '数据库发展史.md', artifactType: 'markdown' as const },
      { path: 'outputs/report.docx', name: 'report.docx', artifactType: 'document' as const },
    ]
    const wrapper = mount(PresentedFileArtifacts, { props: { artifacts } })
    const rows = wrapper.findAll('[data-artifact-path]')

    expect(rows[0]!.text()).toContain('数据库发展史.md')
    expect(rows[0]!.text()).not.toContain('Markdown 文档')
    expect(rows[1]!.text()).toContain('report.docx')
    expect(rows[1]!.text()).not.toContain('Word 文档')
  })

  it('展示图片产物并透传预览事件', async () => {
    const artifacts = [{ path: 'outputs/chart.png', name: 'chart.png', artifactType: 'image' as const }]
    const wrapper = mount(PresentedFileArtifacts, { props: { artifacts } })

    expect(wrapper.text()).toContain('chart.png')

    await wrapper.find('[data-artifact-preview-area="true"]').trigger('click')
    expect(wrapper.emitted('preview')?.[0]).toEqual([artifacts[0]])
  })
})
