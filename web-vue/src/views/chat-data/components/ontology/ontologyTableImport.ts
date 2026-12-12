import type { OntologyPropertyItem } from '../../types'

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

/** 物理列类型 → 本体值类型；未知类型返回空串（不做强约束，由服务端最终校验） */
export function compatibleOntologyValueTypeFromColumn(
  dataType: string | undefined,
): OntologyPropertyItem['value_type'] | '' {
  const normalized = (dataType || '').trim().toLowerCase().split('(', 1)[0]?.trim() || ''
  return TABLE_VALUE_TYPE_MAP[normalized] || ''
}
