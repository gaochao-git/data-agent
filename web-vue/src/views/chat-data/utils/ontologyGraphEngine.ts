/**
 * 图谱渲染引擎偏好（echarts / 3d）。
 * 模块级单例：后台本体管理页与会话工作区里的本体图谱预览共用同一份选择，
 * 同页内切换立即同步，刷新后从 localStorage 恢复；存储被禁用时退回默认值。
 * 历史版本存过 'g6'，已下线，读到非法值时按默认处理。
 */
import { ref } from 'vue'
import { readLocalStorage, writeLocalStorage } from './localStorage'

export type OntologyGraphEngine = 'echarts' | '3d'

const STORAGE_KEY = 'chat-data.ontology-graph-engine'
const DEFAULT_ENGINE: OntologyGraphEngine = '3d'

const isEngine = (value: string | null): value is OntologyGraphEngine =>
  value === 'echarts' || value === '3d'

const saved = readLocalStorage(STORAGE_KEY)

export const ontologyGraphEngine = ref<OntologyGraphEngine>(isEngine(saved) ? saved : DEFAULT_ENGINE)

export const setOntologyGraphEngine = (engine: OntologyGraphEngine): void => {
  ontologyGraphEngine.value = engine
  writeLocalStorage(STORAGE_KEY, engine)
}
