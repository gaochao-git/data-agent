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

  it('按产物类型展示标签，并透传预览与下载事件', async () => {
    const artifacts = [
      { path: 'outputs/report.docx', name: 'report.docx', artifactType: 'document' as const },
      { path: 'outputs/data.xlsx', name: 'data.xlsx', artifactType: 'spreadsheet' as const },
      { path: 'outputs/model.yaml', name: 'model.yaml', artifactType: 'yaml' as const },
    ]
    const wrapper = mount(PresentedFileArtifacts, { props: { artifacts } })

    expect(wrapper.text()).toContain('Word 文档')
    expect(wrapper.text()).toContain('Excel 工作簿')
    expect(wrapper.text()).toContain('YAML 文件')

    const buttons = wrapper.findAll('button')
    await buttons[0]!.trigger('click')
    await buttons[1]!.trigger('click')

    expect(wrapper.emitted('preview')?.[0]).toEqual([artifacts[0]])
    expect(wrapper.emitted('download')?.[0]).toEqual([artifacts[0]])
  })

  it('展示图片产物并透传预览事件', async () => {
    const artifacts = [{ path: 'outputs/chart.png', name: 'chart.png', artifactType: 'image' as const }]
    const wrapper = mount(PresentedFileArtifacts, { props: { artifacts } })

    expect(wrapper.text()).toContain('图片')
    expect(wrapper.text()).toContain('chart.png')

    await wrapper.find('button').trigger('click')
    expect(wrapper.emitted('preview')?.[0]).toEqual([artifacts[0]])
  })
})
