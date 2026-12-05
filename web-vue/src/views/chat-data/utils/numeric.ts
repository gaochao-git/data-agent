const NUMERIC_TEXT_PATTERN = /^[+-]?(?:\d+|\d*\.\d+)$/

const normalizeDecimalText = (value: string): string => {
  const isNegative = value.startsWith('-')
  const unsignedValue = value.replace(/^[+-]/, '')
  const [integerPart = '', fractionPart = ''] = unsignedValue.split('.')
  const normalizedInteger = integerPart.replace(/^0+/, '') || '0'
  const normalizedFraction = fractionPart.replace(/0+$/, '')
  const normalizedValue = normalizedFraction
    ? `${normalizedInteger}.${normalizedFraction}`
    : normalizedInteger

  return isNegative && normalizedValue !== '0' ? `-${normalizedValue}` : normalizedValue
}

export const isNumericValue = (value: unknown): boolean => {
  if (typeof value === 'number') return Number.isFinite(value)
  return typeof value === 'string' && NUMERIC_TEXT_PATTERN.test(value.trim())
}

/**
 * Compare numeric text without converting big integers or high-scale decimals to Number.
 * Returns -1 / 0 / 1, or null when either side is not a finite decimal.
 */
export const compareNumericText = (left: unknown, right: unknown): number | null => {
  const asText = (value: unknown): string | null => {
    if (typeof value === 'number') return Number.isFinite(value) ? String(value) : null
    if (typeof value !== 'string') return null
    const text = value.trim()
    return NUMERIC_TEXT_PATTERN.test(text) ? text : null
  }
  const leftText = asText(left)
  const rightText = asText(right)
  if (leftText === null || rightText === null) return null

  const leftScale = leftText.split('.')[1]?.length || 0
  const rightScale = rightText.split('.')[1]?.length || 0
  const scale = Math.max(leftScale, rightScale)
  const normalize = (text: string): bigint => {
    const negative = text.startsWith('-')
    const unsigned = text.replace(/^[+-]/, '')
    const [integerPart = '', fractionPart = ''] = unsigned.split('.')
    const digits = `${integerPart || '0'}${fractionPart.padEnd(scale, '0')}`.replace(/^0+/, '') || '0'
    const value = BigInt(digits)
    return negative ? -value : value
  }
  const leftValue = normalize(leftText)
  const rightValue = normalize(rightText)
  return leftValue === rightValue ? 0 : leftValue > rightValue ? 1 : -1
}

export const toSafeNumber = (value: unknown): number | null => {
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || Math.abs(value) > Number.MAX_SAFE_INTEGER) return null
    return value
  }
  if (typeof value !== 'string') return null

  const text = value.trim()
  if (!isNumericValue(text)) return null

  const normalized = normalizeDecimalText(text)
  const parsed = Number(normalized)
  if (!Number.isFinite(parsed) || Math.abs(parsed) > Number.MAX_SAFE_INTEGER) return null

  const fractionLength = normalized.split('.')[1]?.length ?? 0
  if (fractionLength === 0) return Number.isSafeInteger(parsed) ? parsed : null
  if (fractionLength > 100) return null

  // Charts may only use decimals that can reproduce the original value at its source scale.
  if (normalizeDecimalText(parsed.toFixed(fractionLength)) !== normalized) return null

  return parsed
}

export const isSafeNumericValue = (value: unknown): boolean => toSafeNumber(value) !== null

export const getSafeNumericColumns = (
  rows: Record<string, unknown>[],
  columns: string[]
): string[] => {
  return columns.filter((column) => {
    const values = rows
      .map(row => row[column])
      .filter(value => value !== null && value !== undefined && String(value).trim() !== '')
    return values.length > 0 && values.every(value => toSafeNumber(value) !== null)
  })
}
