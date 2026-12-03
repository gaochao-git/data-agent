export interface ProjectFileSource {
  key: string | number
  path: string
}

export interface ProjectFileTreeNode {
  key: string
  label: string
  type: 'dir' | 'file'
  rowKey?: string | number
  children?: ProjectFileTreeNode[]
}

const normalizePath = (path: string): string =>
  path.trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '')

export const buildProjectFileTree = (rows: ProjectFileSource[]): ProjectFileTreeNode[] => {
  const root: ProjectFileTreeNode[] = []
  const dirs = new Map<string, ProjectFileTreeNode>()

  const ensureDir = (parts: string[]): ProjectFileTreeNode[] => {
    let children = root
    let path = ''
    for (const part of parts) {
      path = path ? `${path}/${part}` : part
      let node = dirs.get(path)
      if (!node) {
        node = { key: `dir:${path}`, label: part, type: 'dir', children: [] }
        dirs.set(path, node)
        children.push(node)
      }
      children = node.children || []
    }
    return children
  }

  rows.forEach(row => {
    const parts = normalizePath(row.path).split('/').filter(Boolean)
    const fileName = parts.pop() || '未命名文件'
    ensureDir(parts).push({
      key: `file:${row.key}`,
      label: fileName,
      type: 'file',
      rowKey: row.key
    })
  })

  const sortNodes = (nodes: ProjectFileTreeNode[]) => {
    nodes.sort((left, right) => {
      if (left.type !== right.type) return left.type === 'dir' ? -1 : 1
      return left.label.localeCompare(right.label)
    })
    nodes.forEach(node => {
      if (node.children) sortNodes(node.children)
    })
  }
  sortNodes(root)
  return root
}
