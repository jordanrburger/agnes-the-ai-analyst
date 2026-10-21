import { describe, expect, it, vi } from 'vitest'
import { checkDbxRows, normalizeHost, saveDatabricks, type DbxClient } from './databricks'
import { ConnectionSaveError } from './snowflake'
import type { SourceConnection } from './types'

const row = (key: string, schema: string, table: string) => ({ key, schema, table })

function fakeClient(test: { ok: boolean; wait?: boolean; status?: string; error?: string }) {
  const calls: string[] = []
  const created = {
    id: 'dbx1',
    name: 'databricks',
    source_type: 'databricks',
    config: {},
    is_default: true,
  } as unknown as SourceConnection
  const client: DbxClient = {
    updateConnection: vi.fn(async () => created),
    createDefaultConnection: vi.fn(async (_type, _name, config) => {
      calls.push(`post ${String(config.host)}`)
      return created
    }),
    storeSecret: vi.fn(async (_id, _value, kind) => {
      calls.push(`secret ${kind}`)
    }),
    testConnection: vi.fn(async () => {
      calls.push('test')
      return test
    }),
  }
  return { client, calls }
}

const form = {
  host: 'dbc-1.cloud.databricks.com/',
  warehouseId: 'wh1',
  catalog: 'main',
  token: 'dapi',
  semantic: false,
}

describe('databricks', () => {
  it('normalizes a bare workspace host and refuses anything else', () => {
    expect(normalizeHost('dbc-1.cloud.databricks.com/').host).toBe(
      'https://dbc-1.cloud.databricks.com',
    )
    expect(normalizeHost('http://dbc-1.cloud.databricks.com').problem).not.toBeNull()
    expect(normalizeHost('https://dbc-1.cloud.databricks.com/?o=123').problem).not.toBeNull()
    expect(normalizeHost('https://dbc-1.cloud.databricks.com/sql').problem).not.toBeNull()
  })

  it('refuses half-filled, duplicate and clashing rows', () => {
    expect(checkDbxRows([row('a', 'sales', '')]).problem).not.toBeNull()
    expect(
      checkDbxRows([row('a', 'sales', 'orders'), row('b', 'Sales', 'ORDERS')]).problem,
    ).not.toBeNull()
    expect(checkDbxRows([row('a', 'sales', 'orders'), row('b', '', '')]).ready).toHaveLength(1)
  })

  it('saves, stores the token, tests, and reports a warehouse that is still starting', async () => {
    const starting = fakeClient({ ok: true, wait: true, status: 'STARTING' })
    const saved = await saveDatabricks(starting.client, form, undefined, {
      repoint: false,
      widen: false,
    })
    expect(starting.calls).toEqual([
      'post https://dbc-1.cloud.databricks.com',
      'secret storage',
      'test',
    ])
    expect(saved.waitNote).not.toBeNull()

    const failing = fakeClient({ ok: false, error: 'bad token' })
    await expect(
      saveDatabricks(failing.client, form, undefined, { repoint: false, widen: false }),
    ).rejects.toBeInstanceOf(ConnectionSaveError)
  })
})
