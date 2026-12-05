import type { OntologyPropertyDictionary, OntologyPropertyDictionarySource } from '../../types'

export interface PropertyDictionaryTarget {
  datasourceId: string
  tableName: string
  columnName: string
}

export const hasPropertyDictionary = (dictionary?: OntologyPropertyDictionary | null): boolean =>
  !!dictionary &&
  (!!dictionary.enum_ref ||
    !!dictionary.enum_values?.length ||
    !!dictionary.unit ||
    !!dictionary.storage_format)

export const resolvePropertyDictionaryTarget = (
  source?: OntologyPropertyDictionarySource | null
): PropertyDictionaryTarget | null => {
  const datasourceId = String(source?.datasource_id || '').trim()
  const tableName = String(source?.table || '').trim()
  const columnName = String(source?.column || '').trim()
  if (!datasourceId || !tableName || !columnName) return null
  return { datasourceId, tableName, columnName }
}
