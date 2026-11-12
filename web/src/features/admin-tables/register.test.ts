import { describe, expect, it } from 'vitest'
import {
  buildPayload,
  emptyForm,
  validateRegister,
  type PickedTable,
  type RegisterForm,
  type RegisterSource,
} from './register'

const table: PickedTable = { key: 'd.Orders', bucket: 'd', table: 'Orders', path: 'd / Orders' }

function form(source: RegisterSource, change: Partial<RegisterForm> = {}): RegisterForm {
  return { ...emptyForm(source), tables: [table], ...change }
}

describe('buildPayload', () => {
  it('registers a Keboola direct table with its partition settings and filter', () => {
    const payload = buildPayload(
      form('keboola', {
        mode: 'direct',
        connectionId: 'kbc-1',
        strategy: 'partitioned',
        partitionBy: 'day',
        windowDays: '3',
        refresh: 'scheduled',
        schedule: 'every 6h',
        primaryKey: 'id, ts',
        whereFilters: '[{"column":"a","operator":"eq","values":["1"]}]',
      }),
      table,
    )
    expect(payload).toMatchObject({
      name: 'orders',
      source_type: 'keboola',
      query_mode: 'local',
      connection_id: 'kbc-1',
      sync_schedule: 'every 6h',
      primary_key: ['id', 'ts'],
      sync_strategy: 'partitioned',
      incremental_window_days: 3,
      partition_by: 'day',
      partition_granularity: 'month',
      where_filters: [{ column: 'a', operator: 'eq', values: ['1'] }],
    })
  })

  it('wraps a Keboola filtered export as a JSON filter spec', () => {
    const payload = buildPayload(
      form('keboola', { mode: 'custom', whereFilters: '[{"column":"a"}]' }),
      table,
    )
    expect(payload.query_mode).toBe('materialized')
    expect(payload.source_query).toBe('{"where_filters":[{"column":"a"}]}')
    expect(payload.sync_schedule).toBe('on_change')
  })

  it('builds BigQuery live with its fully qualified name and enforcement', () => {
    const payload = buildPayload(
      form('bigquery', { project: 'p', enforcement: 'passthrough' }),
      table,
    )
    expect(payload).toMatchObject({
      query_mode: 'remote',
      bq_fqn: 'p.d.Orders',
      enforcement_mode: 'passthrough',
      profile_after_sync: false,
      sync_schedule: null,
    })
  })

  it('builds Snowflake synced SQL with escaped identifiers', () => {
    const payload = buildPayload(
      form('snowflake', {
        mode: 'synced_whole',
        connectionId: 'sf-1',
        tables: [{ ...table, bucket: 'we"ird' }],
      }),
      { ...table, bucket: 'we"ird' },
    )
    expect(payload).toMatchObject({
      connection_id: 'sf-1',
      query_mode: 'materialized',
      source_query: 'SELECT * FROM sf."we""ird"."Orders"',
    })
  })

  it('builds Databricks live as a remote table that is never server-only', () => {
    const payload = buildPayload(form('databricks', { mode: 'live', serverOnly: true }), table)
    expect(payload).toMatchObject({ query_mode: 'remote', server_only: false })
  })
})

describe('validateRegister', () => {
  it('refuses a custom query without SQL and with several tables', () => {
    const base = form('bigquery', { mode: 'synced_custom' })
    expect(validateRegister(base)).toMatch(/SQL is required/)
    const two = { ...base, customQuery: 'SELECT 1', tables: [table, { ...table, key: 'x' }] }
    expect(validateRegister(two)).toMatch(/one table/)
  })
})
