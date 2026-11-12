import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import { checkBqRows, planBigQuerySave, refusalText, widenTables } from './bigquery'
import type { SourceConnection } from './types'

const saved = {
  id: 'bq1',
  name: 'BigQuery',
  source_type: 'bigquery',
  config: {},
  is_default: true,
  enforcement_mode: 'service',
} as SourceConnection

describe('bigquery', () => {
  it('saves the mode only when it changes, and needs a project for passthrough', () => {
    expect(planBigQuerySave(saved, 'service', '')).toEqual({ kind: 'none' })
    expect(planBigQuerySave(saved, 'passthrough', '')).toEqual({
      kind: 'update',
      id: 'bq1',
      mode: 'passthrough',
    })
    expect(planBigQuerySave(undefined, 'service', '')).toEqual({ kind: 'none' })
    expect(planBigQuerySave(undefined, 'passthrough', '').kind).toBe('refuse')
    expect(planBigQuerySave(undefined, 'service', ' acme ')).toEqual({
      kind: 'create',
      project: 'acme',
      mode: 'service',
    })
  })

  it('refuses a half-filled row and a duplicate', () => {
    const row = (dataset: string, table: string, key = `${dataset}.${table}`) => ({
      key,
      dataset,
      table,
    })
    expect(checkBqRows([row('analytics', '')]).problem).toContain('needs both')
    const check = checkBqRows([
      row('analytics', 'events'),
      row('analytics', 'events', 'dup'),
      row('', ''),
    ])
    expect(check.problem).toContain('listed twice')
    expect(checkBqRows([row('analytics', 'events'), row('', '')]).ready).toHaveLength(1)
  })

  it('names a widening refusal and words the others', () => {
    const widen = new ApiError('conflict', 409, [], {
      reason: 'enforcement_mode_would_widen',
      tables: ['events'],
    })
    expect(widenTables(widen)).toEqual(['events'])
    const blocked = new ApiError('conflict', 409, [], {
      reason: 'passthrough_blocked_by_materialized',
      tables: ['daily'],
    })
    expect(widenTables(blocked)).toBeNull()
    expect(refusalText(blocked, 'x')).toContain('Tables: daily.')
  })
})
