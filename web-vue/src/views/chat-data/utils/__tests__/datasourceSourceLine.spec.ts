import { describe, expect, it } from 'vitest'

import {
  buildDatasourceTemplateSnapshot,
  formatDatasourceSourceLine,
  parseDatasourceSourceLine,
} from '../datasourceSourceLine'

describe('datasourceSourceLine', () => {
  it('兼容旧的 HTTP 四段格式', () => {
    const source = parseDatasourceSourceLine('机构A|ORG_A|http|dw')

    expect(source).toEqual({
      org_name: '机构A',
      org_code: 'ORG_A',
      query_executor_type: 'http',
      database: 'dw',
    })
    expect(formatDatasourceSourceLine(source)).toBe('机构A|ORG_A|http|dw')
  })

  it('解析直连格式并保留 data_zone', () => {
    const source = parseDatasourceSourceLine('机构B|ORG_B|direct|10.0.0.1:3306:demo|internal')

    expect(source).toEqual({
      org_name: '机构B',
      org_code: 'ORG_B',
      data_zone: 'internal',
      query_executor_type: 'direct',
      host: '10.0.0.1',
      port: 3306,
      database: 'demo',
    })
    expect(formatDatasourceSourceLine(source)).toBe('机构B|ORG_B|direct|10.0.0.1:3306:demo|internal')
  })

  it('data_zone 大小写归一化为小写，未填写时不输出第五段', () => {
    const zoned = parseDatasourceSourceLine('机构A|ORG_A|http|dw|EXTERNAL')
    expect(zoned.data_zone).toBe('external')

    const unzoned = parseDatasourceSourceLine('机构A|ORG_A|http|dw')
    expect(unzoned.data_zone).toBeUndefined()
    expect(formatDatasourceSourceLine(unzoned)).toBe('机构A|ORG_A|http|dw')
  })

  it('拒绝非法数据区和非法字段数量', () => {
    expect(() => parseDatasourceSourceLine('机构A|ORG_A|http|dw|large')).toThrow(
      '数据区标识错误，仅支持 external 或 internal'
    )
    expect(() => parseDatasourceSourceLine('机构A|ORG_A|http|dw|external|extra')).toThrow(
      '[|external 或 internal]'
    )
  })

  it('模板快照忽略 data_zone，也不会因第五段失效', () => {
    expect(buildDatasourceTemplateSnapshot('机构A|ORG_A|http|dw|external', 'hive')).toBe('hive|http|ORG_A|dw')
    expect(buildDatasourceTemplateSnapshot('机构B|ORG_B|direct|10.0.0.1:3306:demo|internal', 'mysql')).toBe(
      'mysql|10.0.0.1:3306:demo'
    )
  })
})
