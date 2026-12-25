import { describe, expect, it } from 'vitest'

import { buildSqlEditorResultData } from '../queryResult'

describe('buildSqlEditorResultData', () => {
  it('preserves error_source for the HTTP error source badge', () => {
    const result = JSON.parse(buildSqlEditorResultData({
      status: 'failed',
      columns: [],
      data: [],
      total_count: 0,
      execution_time_ms: 540,
      error: '执行失败',
      error_source: 'remote_http',
      memberDatasourceId: 'org_1',
      memberName: '资和信电子支付有限公司',
    })) as Record<string, unknown>

    expect(result).toMatchObject({
      status: 'failed',
      error: '执行失败',
      error_source: 'remote_http',
      member_datasource_id: 'org_1',
      member_name: '资和信电子支付有限公司',
    })
  })
})
