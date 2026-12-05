import type { ColumnInfo, OntologyPropertyItem } from '../../types'
import { ONTOLOGY_NAME_PATTERN } from './ontologyMeta'

const TABLE_VALUE_TYPE_MAP: Record<string, OntologyPropertyItem['value_type']> = {
  string: 'String',
  varchar: 'String',
  char: 'String',
  text: 'String',
  int: 'Integer',
  integer: 'Integer',
  bigint: 'Integer',
  smallint: 'Integer',
  tinyint: 'Integer',
  long: 'Integer',
  decimal: 'Decimal',
  numeric: 'Decimal',
  double: 'Decimal',
  float: 'Decimal',
  real: 'Decimal',
  boolean: 'Boolean',
  bool: 'Boolean',
  date: 'Date',
  datetime: 'DateTime',
  timestamp: 'DateTime',
}

export interface TableColumnImportItem {
  column_name: string
  original_property_name: string
  property: OntologyPropertyItem
}

export interface TableColumnImportResult {
  properties: OntologyPropertyItem[]
  mappings: Record<string, string>
  addedCount: number
  updatedCount: number
}

export function compatibleOntologyValueTypeFromColumn(
  dataType: string | undefined,
): OntologyPropertyItem['value_type'] | '' {
  const normalized = (dataType || '').trim().toLowerCase().split('(', 1)[0]?.trim() || ''
  return TABLE_VALUE_TYPE_MAP[normalized] || ''
}

export function ontologyValueTypeFromColumn(
  dataType: string | undefined,
): OntologyPropertyItem['value_type'] {
  return compatibleOntologyValueTypeFromColumn(dataType) || 'String'
}

export function uniqueTablePropertyName(
  column: ColumnInfo,
  index: number,
  usedNames: Set<string>,
): string {
  const rawName = (column.name || '').trim()
  const baseName =
    rawName
      .replace(/[^A-Za-z0-9_]/g, '_')
      .replace(/_+/g, '_')
      .slice(0, 128) || `column_${index + 1}`

  if (!ONTOLOGY_NAME_PATTERN.test(baseName)) {
    return `column_${index + 1}`
  }

  let candidate = baseName
  let suffix = 2
  while (usedNames.has(candidate)) {
    const suffixText = `_${suffix}`
    candidate = `${baseName.slice(0, 128 - suffixText.length)}${suffixText}`
    suffix += 1
  }
  usedNames.add(candidate)
  return candidate
}

function isBlankProperty(property: OntologyPropertyItem): boolean {
  return (
    !property.property_name.trim() &&
    !property.display_name.trim() &&
    !property.description.trim() &&
    !property.derivation
  )
}

function cloneProperty(property: OntologyPropertyItem): OntologyPropertyItem {
  return {
    ...property,
    render_hints: { ...(property.render_hints || {}) },
  }
}

export function mergeTableColumnImports(
  properties: OntologyPropertyItem[],
  mappings: Record<string, string>,
  items: TableColumnImportItem[],
  frozenNames: string[],
): TableColumnImportResult {
  const nextProperties = properties
    .filter((property) => !isBlankProperty(property))
    .map(cloneProperty)
  const nextMappings = { ...mappings }
  const frozen = new Set(frozenNames)
  let addedCount = 0
  let updatedCount = 0

  for (const item of items) {
    const imported = cloneProperty(item.property)
    imported.property_name = imported.property_name.trim()
    imported.display_name = imported.display_name.trim()
    if (imported.value_type !== 'enum') imported.enum_ref = ''
    if (imported.value_type === 'Decimal') imported.is_identifier = false

    const currentIndex = item.original_property_name
      ? nextProperties.findIndex(
          (property) => property.property_name === item.original_property_name,
        )
      : -1

    if (currentIndex >= 0) {
      const current = nextProperties[currentIndex]!
      const isFrozen = frozen.has(current.property_name)
      nextProperties[currentIndex] = {
        ...current,
        property_name: isFrozen ? current.property_name : imported.property_name,
        display_name: imported.display_name,
        value_type: imported.value_type,
        enum_ref: imported.value_type === 'enum' ? current.enum_ref : '',
        is_identifier: isFrozen ? current.is_identifier : imported.is_identifier,
        is_title: isFrozen ? current.is_title : imported.is_title,
        render_hints: { ...(current.render_hints || {}) },
      }
      if (item.original_property_name !== nextProperties[currentIndex]!.property_name) {
        delete nextMappings[item.original_property_name]
      }
      updatedCount += 1
    } else {
      nextProperties.push(imported)
      addedCount += 1
    }

    nextMappings[
      nextProperties[currentIndex >= 0 ? currentIndex : nextProperties.length - 1]!.property_name
    ] = item.column_name
  }

  return {
    properties: nextProperties,
    mappings: nextMappings,
    addedCount,
    updatedCount,
  }
}
