import { describe, expect, it } from 'vitest'
import type { KnowledgeRawItem, KnowledgeWikiItem } from '../../types/knowledge'
import {
  buildKnowledgeMindmapOption,
  buildRawMindmapTree,
  buildWikiContentMindmapTree,
  buildWikiMindmapTree,
  countKnowledgeMindmapNodes,
} from '../knowledge/knowledgeMindmapOption'

const baseWiki = {
  content: '', source_ids: [], status: 'draft' as const, created_at: '', updated_at: '',
}
const baseRaw = {
  source_type: 'md', source_url: '', content: '', content_hash: '', created_at: '',
}

describe('knowledgeMindmapOption', () => {
  it('Wiki 按动态分组构树，叶子保留真实节点 id', () => {
    const wiki = [
      { ...baseWiki, id: 'wiki-a', title: '概念 A', group: '主题组' },
      { ...baseWiki, id: 'wiki-b', title: '概念 B', group: '主题组' },
      { ...baseWiki, id: 'wiki-c', title: '未分组条目' },
    ] as KnowledgeWikiItem[]
    const tree = buildWikiMindmapTree(wiki)
    expect(tree.displayName).toBe('Wiki 知识')
    expect(new Set(tree.children.map(item => item.displayName))).toEqual(new Set(['主题组', '未分组']))
    const topicGroup = tree.children.find(item => item.displayName === '主题组')
    expect(topicGroup?.children.map(item => item.nodeId)).toEqual(['wiki:wiki-a', 'wiki:wiki-b'])
    expect(countKnowledgeMindmapNodes(tree)).toBe(6)

    const option = buildKnowledgeMindmapOption(tree)
    expect((option.series as Array<Record<string, unknown>>)[0]?.type).toBe('tree')
    expect(buildKnowledgeMindmapOption(buildWikiMindmapTree([]))).toEqual({})
  })

  it('按 Wiki 正文的 Markdown 标题层级生成该页脑图，忽略代码块里的井号', () => {
    const wiki = {
      ...baseWiki, id: 'wiki-mind', title: '页面标题',
      content: '# 页面标题\n## 第一阶段\n### 子步骤\n## 第二阶段\n```md\n## 不应出现\n```',
    } as KnowledgeWikiItem
    const tree = buildWikiContentMindmapTree(wiki)
    expect(tree.displayName).toBe('页面标题')
    expect(tree.children.map(item => item.displayName)).toEqual(['第一阶段', '第二阶段'])
    expect(tree.children[0]?.children.map(item => item.displayName)).toEqual(['子步骤'])
  })

  it('页内脑图把根标签放在上方，并限制标签最大宽度和图形边界', () => {
    const wiki = { ...baseWiki, id: 'wiki-bounded', title: '很长很长很长的页面标题', content: '## 一级标题\n### 二级标题' } as KnowledgeWikiItem
    const option = buildKnowledgeMindmapOption(buildWikiContentMindmapTree(wiki))
    const series = (option.series as Array<Record<string, unknown>>)[0]!
    expect(series.left).toBe('16%')
    expect(series.right).toBe('18%')
    expect(series.top).toBe('12%')
    expect(series.bottom).toBe('10%')
    expect(series.label).toMatchObject({ width: 140, overflow: 'truncate' })
    expect(series.labelLayout).toMatchObject({ hideOverlap: false })
    const root = (series.data as Array<Record<string, unknown>>)[0]!
    expect(root.label).toMatchObject({ position: 'top' })
  })

  it('raw 按 source_path 构目录树，多文件不会叠错目录路径', () => {
    const raw = [
      { ...baseRaw, id: 'raw-a', title: 'a.md', filename: 'a.md', source_path: 'docs/a.md' },
      { ...baseRaw, id: 'raw-b', title: 'b.md', filename: 'b.md', source_path: 'docs/b.md' },
      { ...baseRaw, id: 'raw-c', title: 'c.md', filename: 'c.md', source_path: 'docs/sub/c.md' },
    ] as KnowledgeRawItem[]
    const tree = buildRawMindmapTree(raw)
    expect(tree.children).toHaveLength(1)
    const docs = tree.children[0]!
    expect(docs.displayName).toBe('docs')
    expect(docs.children.map(item => item.displayName)).toEqual(['sub', 'a.md', 'b.md'])
    expect(docs.children[0]?.children[0]?.nodeId).toBe('raw:raw-c')
    expect(countKnowledgeMindmapNodes(tree)).toBe(6)
  })
})
