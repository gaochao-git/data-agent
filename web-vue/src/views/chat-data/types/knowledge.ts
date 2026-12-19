export type KnowledgeWikiStatus = 'draft' | 'reviewed'

export interface KnowledgeRawOfficePreview {
  available: boolean
  reason?: string
  renderer?: 'officecli-html'
  html?: string
  truncated?: boolean
}

export interface KnowledgeRawItem {
  id: string
  title: string
  source_type: string
  source_url: string
  content: string
  content_hash: string
  created_at: string
  filename?: string
  source_path?: string
  file_size?: number
  mime_type?: string
  created_by?: string
  updated_at?: string
}

export type KnowledgeWikiViewType = 'knowledge' | 'mindmap'
export type KnowledgeViewKind = KnowledgeWikiViewType | 'er' | 'html' | 'architecture' | 'workflow'

export interface KnowledgeViewColumn {
  name: string
  type?: string
  primary_key?: boolean
  nullable?: boolean
  comment?: string
}

export interface KnowledgeViewNode {
  id: string
  label: string
  summary?: string
  columns?: KnowledgeViewColumn[]
}

export interface KnowledgeViewEdge {
  id: string
  source: string
  target: string
  relation: string
  label?: string
  evidence?: string
  source_columns?: string[]
  target_columns?: string[]
}

export interface KnowledgeViewData {
  nodes: KnowledgeViewNode[]
  edges: KnowledgeViewEdge[]
  html?: string
  /** Archify architecture view */
  components?: Array<Record<string, unknown>>
  boundaries?: Array<Record<string, unknown>>
  connections?: Array<Record<string, unknown>>
  /** Archify workflow view */
  lanes?: Array<Record<string, unknown>>
  phases?: Array<Record<string, unknown>>
  mainPath?: string[]
}

export interface KnowledgeViewRecord {
  id: string
  owner_type: 'wiki'
  owner_id: string
  kind: KnowledgeViewKind
  title: string
  summary?: string
  status: 'draft' | 'reviewed'
  origin: 'llm' | 'manual'
  instruction?: string
  created_by?: string
  created_at: string
  updated_at: string
  data: KnowledgeViewData
}

export interface KnowledgeWikiItem {
  id: string
  title: string
  content: string
  source_ids: string[]
  status: KnowledgeWikiStatus
  created_at: string
  updated_at: string
  group?: string
  origin?: 'graphify' | 'manual' | 'llm_wiki'
  summary?: string
  wiki_type?: string
  view_type?: KnowledgeWikiViewType
  manually_edited?: boolean
  generated_hash?: string
  generated_file?: string
  has_pending_update?: boolean
  created_by?: string
}

export interface KnowledgeGraphNode {
  id: string
  label: string
  type: 'raw' | 'wiki' | 'step' | 'directory'
  status?: KnowledgeWikiStatus
  degree: number
  wiki_type?: string
  group?: string
  summary?: string
  wiki_id?: string
  /** raw source_path 的父目录；全局图按其中的第一级目录聚簇。 */
  directory?: string
  directoryKind?: 'wiki' | 'raw'
  itemCount?: number
  internalEdgeCount?: number
}

export interface KnowledgeGraphEdge {
  id: string
  source: string
  target: string
  label: string
  relation?: string
  evidence?: string
}

export interface KnowledgeStats {
  raw_count: number
  wiki_count: number
  reviewed_count: number
  draft_count: number
  node_count: number
  edge_count: number
  uncited_count: number
  isolated_count: number
  pending_update_count?: number
  view_count?: number
}

export interface KnowledgeState {
  raw: KnowledgeRawItem[]
  raw_directories?: string[]
  wiki: KnowledgeWikiItem[]
  wiki_directories?: string[]
  graph: { nodes: KnowledgeGraphNode[]; edges: KnowledgeGraphEdge[] }
  views?: KnowledgeViewRecord[]
  stats: KnowledgeStats
}

export interface KnowledgeBase {
  id: string
  name: string
  description?: string
  created_by?: string
  created_at?: string
  updated_at?: string
  raw_count?: number
  wiki_count?: number
}

export interface KnowledgeGenerationProgress {
  status: string
  stage: string
  updated_at?: string
  logs?: string
}


export interface KnowledgeConceptGraphNode {
  id: string
  label: string
  type: string
  community: string
  source_file: string
  source_location: string
  degree: number
}

export interface KnowledgeConceptGraphEdge {
  source: string
  target: string
  relation: string
  confidence: string
  confidence_score: number
  source_file: string
}

export interface KnowledgeConceptGraphStats {
  node_count: number
  edge_count: number
  community_count: number
  truncated: boolean
  total_node_count: number
  total_edge_count: number
}

export interface KnowledgeConceptGraph {
  available: boolean
  nodes: KnowledgeConceptGraphNode[]
  edges: KnowledgeConceptGraphEdge[]
  stats: KnowledgeConceptGraphStats
}


export interface KnowledgeWikiCompileResult {
  created: number
  skipped: Array<{ title: string; reason: string }>
  warnings: string[]
  pages: Array<{ id: string; title: string }>
  state: KnowledgeState
}


export interface KnowledgeFlowExtractionResult {
  created: number
  skipped: number
  relation_labels: Record<string, string>
}
