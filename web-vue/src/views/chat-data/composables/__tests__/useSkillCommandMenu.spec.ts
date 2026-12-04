import { beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'

vi.mock('../../api', () => ({ getSkills: vi.fn() }))

import { getSkills } from '../../api'
import { useSkillCommandMenu } from '../useSkillCommandMenu'
import type { SkillInfo } from '../../types'

const makeSkill = (name: string, title = name): SkillInfo => ({ name, title, description: `desc-${name}` })
const mockedGetSkills = vi.mocked(getSkills)
const skillsResponse = (skills: SkillInfo[]) => ({
  status: 'success',
  data: { skills, total: skills.length },
} as unknown as Awaited<ReturnType<typeof getSkills>>)

beforeEach(() => {
  mockedGetSkills.mockReset()
  mockedGetSkills.mockResolvedValue(skillsResponse([]))
})

const setup = () => useSkillCommandMenu({
  input: ref(''),
  enabled: ref(true),
})

describe('useSkillCommandMenu multi-select', () => {
  it('appends skills and dedupes by name', () => {
    const { selectedSkills, selectCommandSkill } = setup()
    selectCommandSkill(makeSkill('office', 'Office 文档处理'))
    selectCommandSkill(makeSkill('report', '报告生成'))
    selectCommandSkill(makeSkill('office', 'Office 文档处理'))

    expect(selectedSkills.value.map(skill => skill.name)).toEqual(['office', 'report'])
    expect(selectedSkills.value[0]).toEqual({ name: 'office', title: 'Office 文档处理', description: 'desc-office' })
  })

  it('strips the slash command prefix from input after selecting', () => {
    const input = ref('/off 分析结论')
    const { selectCommandSkill } = useSkillCommandMenu({ input, enabled: ref(true) })

    selectCommandSkill(makeSkill('office'))

    expect(input.value).toBe('分析结论')
  })

  it('removes a single skill by name and clears all', () => {
    const { selectedSkills, selectCommandSkill, removeSelectedSkill, clearSelectedSkills, selectedSkillTitles } = setup()
    selectCommandSkill(makeSkill('a'))
    selectCommandSkill(makeSkill('b', 'B 技能'))

    removeSelectedSkill('a')
    expect(selectedSkillTitles.value).toEqual(['B 技能'])

    clearSelectedSkills()
    expect(selectedSkills.value).toEqual([])
  })

  it('replaces the whole selection for pinned single-skill flows', () => {
    const { selectedSkills, selectCommandSkill, replaceSelectedSkill } = setup()
    selectCommandSkill(makeSkill('a'))
    selectCommandSkill(makeSkill('b'))

    replaceSelectedSkill(makeSkill('skill-creator'))

    expect(selectedSkills.value.map(skill => skill.name)).toEqual(['skill-creator'])
  })
})

describe('useSkillCommandMenu project scope', () => {
  it('loads runtime skills for the current project and reloads after project switch', async () => {
    const input = ref('')
    const projectId = ref('project-a')
    useSkillCommandMenu({
      input,
      enabled: ref(true),
      projectId,
    })

    input.value = '/'
    await nextTick()
    await vi.waitFor(() => {
      expect(mockedGetSkills).toHaveBeenCalledWith({
        scope: 'runtime',
        project_id: 'project-a',
      })
    })

    projectId.value = 'project-b'
    await vi.waitFor(() => {
      expect(mockedGetSkills).toHaveBeenLastCalledWith({
        scope: 'runtime',
        project_id: 'project-b',
      })
    })
  })

  it('ignores a stale response from the project switched away from', async () => {
    let resolveProjectA!: (value: Awaited<ReturnType<typeof getSkills>>) => void
    mockedGetSkills
      .mockReturnValueOnce(new Promise((resolve) => { resolveProjectA = resolve }))
      .mockResolvedValueOnce(skillsResponse([makeSkill('project-b-skill')]))

    const input = ref('')
    const projectId = ref('project-a')
    const { commandSkills } = useSkillCommandMenu({
      input,
      enabled: ref(true),
      projectId,
    })

    input.value = '/'
    await nextTick()
    await vi.waitFor(() => expect(mockedGetSkills).toHaveBeenCalledTimes(1))

    projectId.value = 'project-b'
    await vi.waitFor(() => expect(mockedGetSkills).toHaveBeenCalledTimes(2))

    resolveProjectA(skillsResponse([makeSkill('project-a-skill')]))
    await vi.waitFor(() => {
      expect(commandSkills.value.map(skill => skill.name)).toEqual(['project-b-skill'])
    })
  })
})
