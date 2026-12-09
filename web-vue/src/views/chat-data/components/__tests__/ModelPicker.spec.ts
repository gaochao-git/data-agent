import { mount } from '@vue/test-utils'
import { defineComponent, h, nextTick, ref, watch } from 'vue'
import { describe, expect, it } from 'vitest'

import ModelPicker from '../ModelPicker.vue'

type ModelPickerProps = InstanceType<typeof ModelPicker>['$props']

const mountPicker = (props: ModelPickerProps) => mount(ModelPicker, { props })

const isPanelOpen = (wrapper: ReturnType<typeof mountPicker>) =>
  wrapper.find('[data-model-picker-menu]').exists()

const openPanel = async (wrapper: ReturnType<typeof mountPicker>) => {
  if (!isPanelOpen(wrapper)) await wrapper.find('[title="模型设置"]').trigger('click')
  return wrapper
}

const triggerText = (wrapper: ReturnType<typeof mountPicker>) =>
  wrapper.find('[title="模型设置"]').text()

const findModelRow = async (wrapper: ReturnType<typeof mountPicker>, label: string) => {
  await openPanel(wrapper)
  return wrapper.findAll('button').find(
    b => b.attributes('title') !== '模型设置'
      && !(b.attributes('title') ?? '').startsWith('思考档位')
      && b.text().startsWith(label),
  )!
}

const findLevelButtons = (wrapper: ReturnType<typeof mountPicker>) =>
  wrapper.findAll('button').filter(b => (b.attributes('title') ?? '').startsWith('思考档位'))

const activeLevel = (wrapper: ReturnType<typeof mountPicker>) =>
  findLevelButtons(wrapper).find(b => b.classes().includes('text-blue-600'))?.text()

describe('ModelPicker 模型能力悬浮卡', () => {
  it('能力卡展示输入能力、上下文，并可直接切换推理等级', async () => {
    const wrapper = mountPicker({
      selectedModel: 'model-a',
      modelOptions: [
        {
          id: 'model-a',
          label: '模型 A',
          vlm: true,
          context_window: 128000,
          thinking: { mode: 'optional', efforts: ['low', 'high'], default_on: false, default_effort: null },
        },
      ],
    })
    await openPanel(wrapper)

    const row = await findModelRow(wrapper, '模型 A')
    expect(row.text()).toContain('125K')

    const card = wrapper.find('[data-model-capability-card]')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('文本')
    expect(card.text()).toContain('图片')
    expect(findLevelButtons(wrapper).map(b => b.text())).toEqual(['关闭', '低', '高'])

    await findLevelButtons(wrapper).find(b => b.text() === '高')!.trigger('click')
    expect(wrapper.emitted('update:enableDeepThinking')?.[0]).toEqual([true])
    expect(wrapper.emitted('update:thinkingEffort')?.[0]).toEqual(['high'])
    // 选择档位后模型列表与能力卡一起关闭
    expect(isPanelOpen(wrapper)).toBe(false)
  })

  it('切换非当前模型的档位时，先切模型再落档位（不被模型重置清空）', async () => {
    const wrapper = mountPicker({
      selectedModel: 'model-a',
      modelOptions: [
        { id: 'model-a', label: '模型 A' },
        {
          id: 'model-b',
          label: '模型 B',
          thinking: { mode: 'optional', efforts: ['low', 'high'], default_on: false, default_effort: null },
        },
      ],
    })
    await openPanel(wrapper)

    const cardB = wrapper.findAll('[data-model-capability-card]')[1]!
    await cardB.findAll('button').find(b => b.text() === '高')!.trigger('click')

    expect(wrapper.emitted('update:selectedModel')?.[0]).toEqual(['model-b'])
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('update:enableDeepThinking')?.[0]).toEqual([true])
    expect(wrapper.emitted('update:thinkingEffort')?.[0]).toEqual(['high'])
  })

  it('不支持图片的模型展示「无图片」，无推理能力时展示「不支持推理等级」', async () => {
    const wrapper = mountPicker({
      selectedModel: 'model-a',
      modelOptions: [{ id: 'model-a', label: '模型 A', vlm: false, thinking: { mode: 'none', efforts: [], default_on: false, default_effort: null } }],
    })
    await openPanel(wrapper)

    const card = wrapper.find('[data-model-capability-card]')
    expect(card.text()).toContain('无图片')
    expect(card.text()).toContain('不支持推理等级')
    expect(findLevelButtons(wrapper)).toHaveLength(0)
  })
})

describe('ModelPicker 模型选择', () => {
  it('点击模型直接选中并关闭菜单', async () => {
    const wrapper = mountPicker({
      selectedModel: 'model-a',
      modelOptions: [
        { id: 'model-a', label: '模型 A' },
        { id: 'model-b', label: '模型 B' },
      ],
    })

    const optionB = await findModelRow(wrapper, '模型 B')
    await optionB.trigger('click')

    expect(wrapper.emitted('update:selectedModel')?.[0]).toEqual(['model-b'])
    expect(isPanelOpen(wrapper)).toBe(false)
    await wrapper.setProps({ selectedModel: 'model-b' })
    expect(triggerText(wrapper)).toContain('模型 B')
  })

  it('allowEmpty 时提供「系统默认」选项，选择后回退空值', async () => {
    const wrapper = mountPicker({
      selectedModel: 'model-a',
      modelOptions: [{ id: 'model-a', label: '模型 A' }],
      allowEmpty: true,
    })

    await openPanel(wrapper)
    const systemDefault = wrapper.findAll('button').find(b => b.text() === '系统默认')!
    await systemDefault.trigger('click')

    expect(wrapper.emitted('update:selectedModel')?.[0]).toEqual([''])
    expect(isPanelOpen(wrapper)).toBe(false)
  })

  it('未选模型时入口展示「系统默认」', () => {
    const wrapper = mountPicker({ selectedModel: '', modelOptions: [], allowEmpty: true })
    expect(triggerText(wrapper)).toContain('系统默认')
  })

  it('会话场景无可用模型时入口展示「请配置模型」而非「系统默认」', async () => {
    const wrapper = mountPicker({ selectedModel: '', modelOptions: [] })

    expect(triggerText(wrapper)).toContain('请配置模型')
    expect(triggerText(wrapper)).not.toContain('系统默认')

    await openPanel(wrapper)
    expect(wrapper.text()).toContain('暂无可用模型，请在大模型管理页添加')
  })
})

describe('ModelPicker 推理等级（能力卡内切换）', () => {
  const mountWithThinking = (
    enableDeepThinking: boolean | null,
    thinking?: { mode: 'none' | 'optional' | 'forced'; efforts: string[]; default_on: boolean; default_effort: string | null },
  ) => mountPicker({
    selectedModel: 'model-a',
    modelOptions: [{ id: 'model-a', label: '模型 A', thinking }],
    enableDeepThinking,
    thinkingEffort: null,
  })

  it('未触碰时当前档回退模型 default_on（开且无 efforts → 「开启」高亮）', async () => {
    const wrapper = mountWithThinking(null, { mode: 'optional', efforts: [], default_on: true, default_effort: null })

    await openPanel(wrapper)
    expect(findLevelButtons(wrapper).map(b => b.text())).toEqual(['关闭', '开启'])
    expect(activeLevel(wrapper)).toBe('开启')
  })

  it('点击「开启」从未触碰态发出显式 true', async () => {
    const wrapper = mountWithThinking(null, { mode: 'optional', efforts: [], default_on: false, default_effort: null })

    await openPanel(wrapper)
    await findLevelButtons(wrapper).find(b => b.text() === '开启')!.trigger('click')

    expect(wrapper.emitted('update:enableDeepThinking')?.[0]).toEqual([true])
  })

  it('点击「关闭」发出显式 false', async () => {
    const wrapper = mountWithThinking(true, { mode: 'optional', efforts: ['low'], default_on: true, default_effort: 'low' })

    await openPanel(wrapper)
    expect(findLevelButtons(wrapper).map(b => b.text())).toEqual(['关闭', '低'])
    await findLevelButtons(wrapper).find(b => b.text() === '关闭')!.trigger('click')

    expect(wrapper.emitted('update:enableDeepThinking')?.[0]).toEqual([false])
    expect(wrapper.emitted('update:thinkingEffort')).toBeUndefined()
  })

  it('effort 档点击同时发出开启与档位，default_effort 高亮', async () => {
    const wrapper = mountWithThinking(null, { mode: 'optional', efforts: ['low', 'medium', 'high'], default_on: true, default_effort: 'high' })

    await openPanel(wrapper)
    expect(findLevelButtons(wrapper).map(b => b.text())).toEqual(['关闭', '低', '中', '高'])
    expect(activeLevel(wrapper)).toBe('高')

    await findLevelButtons(wrapper).find(b => b.text() === '低')!.trigger('click')
    expect(wrapper.emitted('update:enableDeepThinking')?.[0]).toEqual([true])
    expect(wrapper.emitted('update:thinkingEffort')?.[0]).toEqual(['low'])
  })

  it('forced 模型恒开：只列 efforts 档（无「关闭」），default_effort 高亮', async () => {
    const wrapper = mountWithThinking(false, { mode: 'forced', efforts: ['low', 'high'], default_on: false, default_effort: 'high' })

    await openPanel(wrapper)
    expect(findLevelButtons(wrapper).map(b => b.text())).toEqual(['低', '高'])
    expect(activeLevel(wrapper)).toBe('高')

    await findLevelButtons(wrapper).find(b => b.text() === '低')!.trigger('click')
    expect(wrapper.emitted('update:enableDeepThinking')?.[0]).toEqual([true])
    expect(wrapper.emitted('update:thinkingEffort')?.[0]).toEqual(['low'])
  })

  it('none 模型：能力卡提示不支持，触发器不展示档位文案', async () => {
    const wrapper = mountWithThinking(true, { mode: 'none', efforts: [], default_on: false, default_effort: null })

    expect(triggerText(wrapper)).not.toContain('关闭')
    expect(triggerText(wrapper)).not.toContain('开启')

    await openPanel(wrapper)
    expect(wrapper.find('[data-model-capability-card]').text()).toContain('不支持推理等级')
    expect(triggerText(wrapper)).not.toContain('关闭')
  })

  it('触发器内联展示当前档位文案', () => {
    const off = mountPicker({
      selectedModel: 'model-a',
      modelOptions: [{ id: 'model-a', label: '模型 A', thinking: { mode: 'optional', efforts: ['low'], default_on: true, default_effort: null } }],
      enableDeepThinking: false,
    })
    expect(triggerText(off)).toContain('关闭')

    const high = mountPicker({
      selectedModel: 'model-a',
      modelOptions: [{ id: 'model-a', label: '模型 A', thinking: { mode: 'optional', efforts: ['low', 'high'], default_on: true, default_effort: 'high' } }],
      enableDeepThinking: null,
    })
    expect(triggerText(high)).toContain('高')
  })
})

describe('ModelPicker 定时任务组合（allowEmpty + 能力卡）', () => {
  const mountSchedule = (enableDeepThinking: boolean | null = null) =>
    mountPicker({
      selectedModel: 'model-a',
      modelOptions: [{ id: 'model-a', label: '模型 A', thinking: { mode: 'optional', efforts: ['low', 'high'], default_on: false, default_effort: 'high' } }],
      enableDeepThinking,
      thinkingEffort: null,
      allowEmpty: true,
    })

  it('allowEmpty 与推理等级共存，交互与主对话一致', async () => {
    // 未触碰：当前档回退 default_on（false → 「关闭」高亮），点「低」发出显式 true + low
    const untouched = mountSchedule()
    await openPanel(untouched)
    expect(activeLevel(untouched)).toBe('关闭')

    await findLevelButtons(untouched).find(b => b.text() === '低')!.trigger('click')
    expect(untouched.emitted('update:enableDeepThinking')?.[0]).toEqual([true])
    expect(untouched.emitted('update:thinkingEffort')?.[0]).toEqual(['low'])
  })

  it('选「系统默认」模型后入口不再展示推理档位', async () => {
    const wrapper = mountSchedule(true)
    await openPanel(wrapper)

    const systemDefault = wrapper.findAll('button').find(b => b.text() === '系统默认')!
    await systemDefault.trigger('click')

    expect(wrapper.emitted('update:selectedModel')?.[0]).toEqual([''])
    await wrapper.setProps({ selectedModel: '' })
    expect(triggerText(wrapper)).not.toContain('关闭')
    expect(triggerText(wrapper)).not.toContain('高')
  })
})

describe('ModelPicker 能力卡自适应方向', () => {
  const mountOne = () => mountPicker({
    selectedModel: 'model-a',
    modelOptions: [{
      id: 'model-a',
      label: '模型 A',
      thinking: { mode: 'optional', efforts: ['low', 'high'], default_on: false, default_effort: null },
    }],
  })

  const setInnerWidth = (width: number) => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: width })
  }

  const mockRowRight = (row: { element: Element }, right: number) => {
    row.element.getBoundingClientRect = () => ({
      right, left: right - 260, top: 0, bottom: 0, width: 260, height: 24, x: right - 260, y: 0,
      toJSON: () => ({}),
    }) as DOMRect
  }

  it('右侧空间不足时能力卡翻转到左侧、箭头朝右', async () => {
    setInnerWidth(1100)
    const wrapper = mountOne()
    await openPanel(wrapper)
    const row = await findModelRow(wrapper, '模型 A')
    mockRowRight(row, 1000)
    await row.trigger('mouseenter')

    const card = wrapper.find('[data-model-capability-card]')
    expect(card.classes()).toContain('right-full')
    expect(card.find('svg').attributes('class')).toContain('-right-[7px]')
  })

  it('右侧空间充足时能力卡在右侧展开、箭头朝左', async () => {
    setInnerWidth(2000)
    const wrapper = mountOne()
    await openPanel(wrapper)
    const row = await findModelRow(wrapper, '模型 A')
    mockRowRight(row, 800)
    await row.trigger('mouseenter')

    const card = wrapper.find('[data-model-capability-card]')
    expect(card.classes()).toContain('left-full')
    expect(card.find('svg').attributes('class')).toContain('-left-[7px]')
  })
})

describe('ModelPicker 与父级模型重置的时序', () => {
  // 复刻 Conversation.vue 的行为：selectedModel 变化时把思考意图重置为 null。
  // 首次点击非当前模型的档位必须在该重置之后落点，否则会被清空。
  const Harness = defineComponent({
    setup() {
      const selectedModel = ref('model-a')
      const enableDeepThinking = ref<boolean | null>(null)
      const thinkingEffort = ref<string | null>(null)
      watch(selectedModel, () => {
        enableDeepThinking.value = null
        thinkingEffort.value = null
      })
      const modelOptions = [
        { id: 'model-a', label: '模型 A' },
        {
          id: 'model-b',
          label: '模型 B',
          thinking: { mode: 'optional' as const, efforts: ['low', 'high'], default_on: false, default_effort: null },
        },
      ]
      return () => h(ModelPicker, {
        selectedModel: selectedModel.value,
        modelOptions,
        enableDeepThinking: enableDeepThinking.value,
        thinkingEffort: thinkingEffort.value,
        'onUpdate:selectedModel': (value: string) => { selectedModel.value = value },
        'onUpdate:enableDeepThinking': (value: boolean) => { enableDeepThinking.value = value },
        'onUpdate:thinkingEffort': (value: string) => { thinkingEffort.value = value },
      })
    },
  })

  it('首次点击非当前模型档位，重置后档位仍然生效', async () => {
    const wrapper = mount(Harness)
    await wrapper.find('[title="模型设置"]').trigger('click')

    const cardB = wrapper.findAll('[data-model-capability-card]')[1]!
    await cardB.findAll('button').find(b => b.text() === '高')!.trigger('click')

    // 父级 watch 重置与 nextTick 落档位都在同一刷新周期内完成
    await nextTick()
    await nextTick()

    const text = wrapper.find('[title="模型设置"]').text()
    expect(text).toContain('模型 B')
    expect(text).toContain('高')
  })
})
