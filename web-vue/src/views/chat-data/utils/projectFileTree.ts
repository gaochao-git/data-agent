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
  rowKey?: string | number
  size?: number
  children?: ProjectFileTreeNode[]
}

/** 概览文件树根节点的 key：目录节点 key 约定为 `dir:<路径>`，根目录路径为空串。 */
export const PROJECT_ROOT_NODE_KEY = 'dir:'

/**
 * 概览文件树的根节点：以项目名命名、路径为空串（即项目根目录）。
 * 只用于展示与定位，项目内相对路径不因此多出一层。
 */
export const buildProjectRootNode = (
  label: string,
  children: ProjectFileTreeNode[]
): ProjectFileTreeNode => ({
  key: PROJECT_ROOT_NODE_KEY,
  label,
  type: 'dir',
  path: '',
  children
})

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
  return root
}
