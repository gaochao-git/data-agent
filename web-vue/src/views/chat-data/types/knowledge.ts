export type KnowledgeWikiStatus = 'draft' | 'reviewed'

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

export interface KnowledgeWikiItem {
  id: string
  title: string
  content: string
  source_ids: string[]
  status: KnowledgeWikiStatus
  created_at: string
  updated_at: string
  group?: string
  origin?: 'graphify' | 'manual'
  manually_edited?: boolean
  generated_hash?: string
  generated_file?: string
  has_pending_update?: boolean
  created_by?: string
}

export interface KnowledgeGraphNode {
  id: string
  label: string
  type: 'raw' | 'wiki'
  status?: KnowledgeWikiStatus
  degree: number
}

export interface KnowledgeGraphEdge {
  id: string
  source: string
  target: string
  label: string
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
}

export interface KnowledgeState {
  raw: KnowledgeRawItem[]
  wiki: KnowledgeWikiItem[]
  wiki_directories?: string[]
  graph: { nodes: KnowledgeGraphNode[]; edges: KnowledgeGraphEdge[] }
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
