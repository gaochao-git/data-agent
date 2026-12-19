import { describe, expect, it } from 'vitest'
import { linkifyWikiMentions, parseWikiLinkHref } from '../wikiLinks'

describe('wikiLinks', () => {
  it('把 [[标题]] / [[标题|别名]] 转成可点击链接，保留代码块内容', () => {
    const content = '关联 [[概念 B]] 和 [[概念 C|别名 C]]。\n```\n[[代码块内]]\n```'
    expect(linkifyWikiMentions(content)).toContain('[概念 B](#wiki:%E6%A6%82%E5%BF%B5%20B)')
    expect(linkifyWikiMentions(content)).toContain('[别名 C](#wiki:%E6%A6%82%E5%BF%B5%20C)')
    expect(linkifyWikiMentions(content)).toContain('[[代码块内]]')
  })

  it('解析 [[链接]] 和相对 .md 链接，忽略外链', () => {
    expect(parseWikiLinkHref('#wiki:%E6%A6%82%E5%BF%B5')).toEqual({ title: '概念' })
    expect(parseWikiLinkHref('docs/Community%202.md#section')).toEqual({ file: 'Community 2.md' })
    expect(parseWikiLinkHref('https://example.com/a.md')).toBeNull()
    expect(parseWikiLinkHref('intro')).toBeNull()
  })
})
