import { describe, expect, it } from 'vitest'
import {
  projectFileCount
} from '../projectAdmin'
import { PROJECT_ROOT_NODE_KEY, buildProjectFileTree, buildProjectRootNode } from '../projectFileTree'

describe('projectAdmin', () => {
  it('counts files from either list or detail payloads', () => {
    expect(projectFileCount(null)).toBe(0)
    expect(projectFileCount({ project_file_count: 3 } as never)).toBe(3)
    expect(
      projectFileCount({
        project_file_count: 0,
        plugin_names: [],
        project_files: [
          { path: 'a.md', size: 1, update_time: '' },
          { path: 'b.md', size: 2, update_time: '' }
        ]
      })
    ).toBe(0)
    expect(
      projectFileCount({
        plugin_names: [],
        project_files: [
          { path: 'a.md', size: 1, update_time: '' },
          { path: 'b.md', size: 2, update_time: '' }
        ]
      } as never)
    ).toBe(2)
  })

  it('builds a stable project file directory tree', () => {
    const tree = buildProjectFileTree(
      [
        { key: 'a', path: 'context/rules.md', size: 2048 },
        { key: 'b', path: 'AGENTS.md' }
      ],
      [{ path: 'context/empty' }, { path: 'context/empty/templates' }]
    )
    expect(tree[0]?.label).toBe('context')
    expect(tree[0]?.children?.[0]?.label).toBe('empty')
    expect(tree[0]?.children?.[0]?.children?.[0]?.label).toBe('templates')
    expect(tree[0]?.children?.[1]?.label).toBe('rules.md')
    expect(tree[0]?.children?.[1]?.size).toBe(2048)
    expect(tree[0]?.path).toBe('context')
    expect(tree[1]?.label).toBe('AGENTS.md')
    expect(tree[1]?.type).toBe('file')
  })

  it('wraps the directory tree in a root node named after the project', () => {
    const root = buildProjectRootNode(
      '支付领域本体查询',
      buildProjectFileTree([{ key: 'a', path: 'AGENTS.md' }])
    )

    expect(root.key).toBe(PROJECT_ROOT_NODE_KEY)
    expect(root.label).toBe('支付领域本体查询')
    expect(root.type).toBe('dir')
    // 根节点只是展示外壳：路径仍是空串，文件相对路径不多出一层
    expect(root.path).toBe('')
    expect(root.children?.map(node => node.path)).toEqual(['AGENTS.md'])
  })
})
