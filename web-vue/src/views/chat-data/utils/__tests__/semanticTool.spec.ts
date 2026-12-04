import { describe, expect, it } from 'vitest'
import { getQueryResultError, getRenderableQueryResultData, isQueryResultRenderTool } from '../semanticTool'

describe('semanticTool query result delivery', () => {
  it('exposes generic tool failures without rendering a result panel', () => {
    const result = JSON.stringify({
      status: 'failed',
      err: '查询已执行，但结果保存失败，当前无法展示或继续分析',
      render_format: 'none',
      render_data: null,
    })

    expect(getQueryResultError(result)).toBe('查询已执行，但结果保存失败，当前无法展示或继续分析')
    expect(getRenderableQueryResultData(result)).toBe('')
  })

  it('keeps persisted result sets renderable', () => {
    const result = JSON.stringify({
      status: 'succeeded',
      err: null,
      render_format: 'result_set',
      render_data: { result_id: 'result-1', total_count: 10 },
    })

    expect(getQueryResultError(result)).toBe('')
    expect(JSON.parse(getRenderableQueryResultData(result))).toMatchObject({
      status: 'succeeded',
      result_id: 'result-1',
      total_count: 10,
    })
  })

  it('renders recognized result formats and ignores unrelated tool results', () => {
    const result = JSON.stringify({
      status: 'succeeded',
      err: null,
      render_format: 'table',
      render_data: {
        columns: ['value'],
        data: [{ value: 1 }],
      },
    })

    expect(getQueryResultError(result)).toBe('')
    expect(JSON.parse(getRenderableQueryResultData(result))).toMatchObject({
      status: 'succeeded',
      columns: ['value'],
      data: [{ value: 1 }],
    })
    expect(isQueryResultRenderTool({
      tool_name: 'mcp_chatdata_query_execute',
      args: { sql: 'select 1' },
      result,
    })).toBe(true)
    expect(isQueryResultRenderTool({
      tool_name: 'ordinary_tool',
      args: {},
      result: JSON.stringify({ ok: true }),
    })).toBe(false)
  })

  it('keeps unknown render formats out of the query result panel', () => {
    const result = JSON.stringify({
      status: 'succeeded',
      err: null,
      render_format: 'future_widget',
      render_data: { payload: 'keep raw' },
    })

    expect(isQueryResultRenderTool({
      tool_name: 'future_tool',
      args: {},
      result,
    })).toBe(false)
    expect(getRenderableQueryResultData(result)).toBe('')
  })

  it('keeps legacy query-result history renderable', () => {
    const result = JSON.stringify({
      type: 'query_result',
      version: 1,
      status: 'succeeded',
      data: null,
      error: null,
      meta: {
        result_id: 'result-1',
        query_mode: 'sql',
        sql: 'select 1',
      },
    })

    expect(getQueryResultError(result)).toBe('')
    expect(JSON.parse(getRenderableQueryResultData(result))).toMatchObject({
      result_id: 'result-1',
      context: {
        query_mode: 'sql',
        sql: 'select 1',
      },
    })
  })
})
