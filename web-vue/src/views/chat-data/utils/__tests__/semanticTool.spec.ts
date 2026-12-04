import { describe, expect, it } from 'vitest'
import { getQueryResultError, getRenderableQueryResultData, isQueryResultRenderTool } from '../semanticTool'

describe('semanticTool query result delivery', () => {
  it('exposes structured query delivery failures without rendering a result panel', () => {
    const result = JSON.stringify({
      type: 'query_result',
      version: 1,
      status: 'failed',
      data: null,
      error: '查询已执行，但结果保存失败，当前无法展示或继续分析',
      meta: { result_persisted: false },
    })

    expect(getQueryResultError(result)).toBe('查询已执行，但结果保存失败，当前无法展示或继续分析')
    expect(getRenderableQueryResultData(result)).toBe('')
  })

  it('keeps persisted query results renderable', () => {
    const result = JSON.stringify({
      type: 'query_result',
      status: 'succeeded',
      data: null,
      error: null,
      meta: { result_id: 'result-1' },
    })

    expect(getQueryResultError(result)).toBe('')
    expect(getRenderableQueryResultData(result)).toBe(result)
  })

  it('normalizes the internal query MCP result envelope', () => {
    const result = JSON.stringify({
      type: 'chatdata_internal_tool_result',
      version: 1,
      kind: 'query_result',
      payload: {
        status: 'succeeded',
        sql: 'select 1',
        results: [{ status: 'succeeded', data: [{ value: 1 }] }],
      },
      meta: { query_mode: 'sql' },
    })

    expect(getQueryResultError(result)).toBe('')
    expect(getRenderableQueryResultData(result)).toContain('"value":1')
    expect(isQueryResultRenderTool({
      tool_name: 'mcp_chatdata_query_execute',
      args: { sql: 'select 1' },
      result,
    })).toBe(true)
  })
})
