import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  bqInitialValues,
  bqPayload,
  kbInitialValues,
  kbPayload,
  SCHEDULE_REQUIRED,
} from './editForm'
import type { RegistryRow } from './types'

const row = (fields: Partial<RegistryRow>) => ({ id: 't', name: 't', ...fields }) as RegistryRow

describe('edit payloads', () => {
  it('saves a BigQuery live row with a recomposed bq_fqn and no widening', () => {
    const r = row({
      source_type: 'bigquery',
      query_mode: 'remote',
      bucket: 'label',
      source_table: 'orders',
      bq_fqn: 'proj.real_ds.orders',
    })
    const payload = bqPayload({ ...bqInitialValues(r), description: ' hello ' }, r)
    expect(payload).toMatchObject({
      query_mode: 'remote',
      server_only: false,
      source_query: null,
      bucket: 'label',
      source_table: 'orders',
      bq_fqn: 'proj.real_ds.orders',
      description: 'hello',
      sync_schedule: null,
    })
    expect(payload).not.toHaveProperty('enforcement_mode')
  })

  it('saves a synced whole-table BigQuery row as SELECT * and a custom one without clearing bucket', () => {
    const whole = row({
      source_type: 'bigquery',
      query_mode: 'materialized',
      source_query: 'SELECT * FROM bq."ds"."tbl"',
    })
    const initial = bqInitialValues(whole)
    expect(initial).toMatchObject({
      access: 'synced',
      sync: 'whole',
      dataset: 'ds',
      source_table: 'tbl',
    })
    expect(bqPayload(initial, whole)).toMatchObject({
      source_query: 'SELECT * FROM bq."ds"."tbl"',
      bucket: 'ds',
      source_table: 'tbl',
    })
    const custom = row({
      source_type: 'bigquery',
      query_mode: 'materialized',
      bucket: 'ds',
      source_query: 'SELECT a FROM x',
    })
    const payload = bqPayload({ ...bqInitialValues(custom), enforcement: 'passthrough' }, custom)
    expect(payload).toMatchObject({
      source_query: 'SELECT a FROM x',
      enforcement_mode: 'passthrough',
    })
    expect(payload).not.toHaveProperty('bucket')
  })

  it('clears every direct-extract field the chosen strategy does not use', () => {
    const r = row({
      source_type: 'keboola',
      query_mode: 'local',
      bucket: 'in.c-a',
      source_table: 'b',
      sync_strategy: 'incremental',
      incremental_window_days: 3,
      partition_by: 'old',
      sync_schedule: 'on_change',
    })
    const payload = kbPayload({ ...kbInitialValues(r), strategy: 'full_refresh' })
    expect(payload).toMatchObject({
      query_mode: 'local',
      sync_schedule: 'on_change',
      incremental_window_days: null,
      partition_by: null,
      where_filters: null,
    })
  })

  it('refuses SQL, unknown keys and an empty schedule on a Keboola save', () => {
    const r = row({
      source_type: 'keboola',
      query_mode: 'materialized',
      bucket: 'b',
      source_table: 't',
    })
    const base = { ...kbInitialValues(r), refresh: 'on_change' }
    expect(() => kbPayload({ ...base, mode: 'custom', filter: 'SELECT 1' })).toThrow(/not SQL/)
    expect(() => kbPayload({ ...base, mode: 'custom', filter: '{"where_filter": []}' })).toThrow(
      /unknown key\(s\) where_filter/,
    )
    const empty = (() => {
      try {
        kbPayload({ ...base, mode: 'whole', refresh: 'scheduled', schedule: '  ' })
      } catch (error) {
        return error
      }
    })()
    expect(empty).toBeInstanceOf(ApiError)
    expect(empty).toMatchObject({
      fieldErrors: [{ field: 'schedule', message: SCHEDULE_REQUIRED }],
    })
    expect(
      kbPayload({ ...base, mode: 'whole', refresh: 'scheduled', schedule: 'every 6h' }),
    ).toMatchObject({ sync_schedule: 'every 6h' })
    expect(kbPayload({ ...base, mode: 'whole' })).toMatchObject({ source_query: null })
  })
  it('sends connection_id only when the Keboola connection changed', () => {
    const r = row({
      source_type: 'keboola',
      query_mode: 'local',
      bucket: 'in.c-demo',
      source_table: 'customers',
      sync_schedule: 'daily 03:00',
      connection_id: 'conn-a',
    })
    const base = kbInitialValues(r)
    expect(kbPayload(base, r)).not.toHaveProperty('connection_id')
    expect(kbPayload({ ...base, connection_id: 'conn-b' }, r)).toMatchObject({
      connection_id: 'conn-b',
    })
    expect(kbPayload({ ...base, connection_id: '' }, r)).toMatchObject({ connection_id: null })
  })
})
