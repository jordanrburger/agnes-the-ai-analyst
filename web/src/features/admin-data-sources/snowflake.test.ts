import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  EMPTY_SF_FORM,
  SnowflakeSaveError,
  checkSfForm,
  checkSfRows,
  saveSnowflake,
  sfRefusal,
  sfTableName,
  type SfForm,
  type SnowflakeClient,
} from './snowflake'
import type { SourceConnection } from './types'

const filled: SfForm = {
  ...EMPTY_SF_FORM,
  account: 'xy12345',
  user: 'agnes',
  database: 'ANALYTICS',
  warehouse: 'WH',
}

const stored = (auth: string, hasSecret = true) =>
  ({
    id: 'sf1',
    name: 'snowflake',
    source_type: 'snowflake',
    config: { auth_type: auth },
    has_secret: hasSecret,
    is_default: true,
    has_master_secret: false,
    has_passphrase_secret: false,
    has_chat_tools: false,
  }) as SourceConnection

function fakeClient(failOn?: string) {
  const calls: string[] = []
  const client: SnowflakeClient = {
    updateConnection: vi.fn(async (id, body, confirm) => {
      calls.push(
        `put ${String(body.config?.auth_type)} repoint=${String(confirm?.repoint ?? false)}`,
      )
      return stored(String(body.config?.auth_type))
    }),
    createDefaultConnection: vi.fn(async () => {
      calls.push('post')
      return stored('key_pair', false)
    }),
    storeSecret: vi.fn(async (_id, _value, kind) => {
      calls.push(`secret ${kind}`)
      if (kind === failOn) throw new Error('refused')
    }),
  }
  return { client, calls }
}

describe('snowflake', () => {
  it('asks for what is missing, and for the new credential on a mode switch', () => {
    expect(checkSfForm(EMPTY_SF_FORM, undefined)).toContain('required')
    expect(checkSfForm(filled, undefined)).toBe('Snowflake private key is required.')
    expect(checkSfForm(filled, stored('key_pair'))).toBeNull()
    expect(checkSfForm({ ...filled, authType: 'password' }, stored('key_pair'))).toContain(
      'Switching to password',
    )
  })

  it('stores the passphrase before the key, and rolls the mode back when a write fails', async () => {
    const created = fakeClient()
    await saveSnowflake(
      created.client,
      { ...filled, privateKey: 'PEM', passphrase: '' },
      undefined,
      { repoint: false, widen: false },
    )
    expect(created.calls).toEqual(['post', 'secret passphrase', 'secret storage'])

    const switched = fakeClient('storage')
    await expect(
      saveSnowflake(
        switched.client,
        { ...filled, authType: 'password', password: 'pw' },
        stored('key_pair'),
        { repoint: false, widen: false },
      ),
    ).rejects.toBeInstanceOf(SnowflakeSaveError)
    expect(switched.calls).toEqual([
      'put password repoint=false',
      'secret storage',
      'put key_pair repoint=true',
    ])
  })

  it('words a repoint refusal and names tables by schema and table', () => {
    const refusal = sfRefusal(
      new ApiError('conflict', 409, [], {
        error: 'connection_change_affects_registrations',
        affected_tables: 2,
        changes: [{ field: 'database', before: 'A', after: 'B' }],
        sample_tables: ['orders'],
      }),
    )
    expect(refusal?.kind).toBe('repoint')
    expect(refusal?.text).toContain('2 registered tables')
    expect(sfTableName('PUBLIC', 'Orders-2024')).toBe('public_orders_2024')
    const clash = checkSfRows(new Map(), [
      { key: 'a', schema: 'PUBLIC', table: 'ORDERS', mode: 'remote' },
      { key: 'b', schema: 'PUBLIC', table: 'Orders', mode: 'remote' },
    ])
    expect(clash.problem).toContain('would both be registered as “public_orders”')
  })
})
