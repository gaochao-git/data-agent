/** Wiki 文本内的双链：显示模式把 [[标题]] 转成可点击 Markdown 链接。 */
const WIKI_MENTION_PATTERN = /\[\[([^\[\]|]+)(?:\|([^\]]+))?\]\]/g

export interface WikiLinkTarget {
  title?: string
  file?: string
}

export const linkifyWikiMentions = (content: string): string => {
  const source = String(content || '')
  return source
    .split(/(```[\s\S]*?```)/g)
    .map((part, index) => {
      if (index % 2 === 1) return part
      return part.replace(WIKI_MENTION_PATTERN, (_match: string, target: string, alias?: string) => {
        const title = String(target).trim()
        const label = String(alias || title).trim()
        return `[${label}](#wiki:${encodeURIComponent(title)})`
      })
    })
    .join('')
}

export const parseWikiLinkHref = (href: string): WikiLinkTarget | null => {
  const value = String(href || '').trim()
  if (!value) return null
  if (value.startsWith('#wiki:')) {
    try {
      return { title: decodeURIComponent(value.slice('#wiki:'.length)) }
    } catch {
      return { title: value.slice('#wiki:'.length) }
    }
  }
  if (/^(https?:|mailto:|tel:)/i.test(value)) return null
  const path = value.split('#')[0]!.split('?')[0]!
  if (!path.toLowerCase().endsWith('.md')) return null
  const filename = path.split('/').pop() || ''
  try {
    return { file: decodeURIComponent(filename) }
  } catch {
    return { file: filename }
  }
}
