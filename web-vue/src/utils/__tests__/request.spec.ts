import { describe, expect, it } from 'vitest'
// @ts-expect-error -- request.js 是现有 JS 工具模块，没有独立声明文件
import { isFormDataPayload } from '../request'

describe('request duplicate-submit guard', () => {
  it('FormData 不参与 JSON 字符串化的重复提交判断', () => {
    expect(isFormDataPayload(new FormData())).toBe(true)
    expect(isFormDataPayload({ file: 'a' })).toBe(false)
    expect(isFormDataPayload('text')).toBe(false)
  })
})
