import { describe, expect, it } from 'vitest'
import {
  ACCEPTED_FILE_TYPES,
  PROJECT_FILE_TYPES,
  TEXT_FILE_TYPES
} from '../uploadLimits'

describe('uploadLimits', () => {
  it('shares global upload types with project file import', () => {
    expect(PROJECT_FILE_TYPES.filter(type => TEXT_FILE_TYPES.includes(type))).toEqual(
      TEXT_FILE_TYPES
    )
    expect(PROJECT_FILE_TYPES).toEqual(expect.arrayContaining(ACCEPTED_FILE_TYPES))
  })

  it('adds YAML project configuration types beyond global uploads', () => {
    expect(PROJECT_FILE_TYPES).toEqual([...ACCEPTED_FILE_TYPES, '.yaml', '.yml'])
  })
})
