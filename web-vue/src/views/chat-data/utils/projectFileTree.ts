export interface ProjectFileSource {
  key: string | number
  path: string
  size?: number
}

export interface ProjectDirectorySource {
  path: string
}

export interface ProjectFileTreeNode {
  key: string
  label: string
  type: 'dir' | 'file'
  path: string
  /** 项目根目录的展示节点：只用于显示上传目录名，不能重命名或删除。 */
  virtual?: boolean
  rowKey?: string | number
  size?: number
  fileCount?: number
  children?: ProjectFileTreeNode[]
}

const normalizePath = (path: string): string =>
  path.trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '')

export const buildProjectFileTree = (
  rows: ProjectFileSource[],
  directories: ProjectDirectorySource[] = []
): ProjectFileTreeNode[] => {
  const root: ProjectFileTreeNode[] = []
  const dirs = new Map<string, ProjectFileTreeNode>()

  const ensureDir = (parts: string[]): ProjectFileTreeNode[] => {
    let children = root
    let path = ''
    for (const part of parts) {
      path = path ? `${path}/${part}` : part
      let node = dirs.get(path)
      if (!node) {
        node = { key: `dir:${path}`, label: part, type: 'dir', path, children: [] }
        dirs.set(path, node)
        children.push(node)
      }
      children = node.children || []
    }
    return children
  }

  directories.forEach(directory => {
    ensureDir(normalizePath(directory.path).split('/').filter(Boolean))
  })

  rows.forEach(row => {
    const parts = normalizePath(row.path).split('/').filter(Boolean)
    const fileName = parts.pop() || '未命名文件'
    ensureDir(parts).push({
      key: `file:${row.key}`,
      label: fileName,
      type: 'file',
      path: normalizePath(row.path),
      rowKey: row.key,
      size: row.size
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

  const countFiles = (nodes: ProjectFileTreeNode[]): number => {
    let total = 0
    nodes.forEach(node => {
      if (node.type === 'file') {
        total += 1
        return
      }
      const childCount = countFiles(node.children || [])
      node.fileCount = childCount
      total += childCount
    })
    return total
  }
  countFiles(root)

  return root
}
