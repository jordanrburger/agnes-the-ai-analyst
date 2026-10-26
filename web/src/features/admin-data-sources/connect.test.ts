import { describe, expect, it, vi } from 'vitest'
import type { AdminDataSourcesClient } from './api'
import { ConnectError, EMPTY_KEBOOLA_FORM, connectKeboola } from './connect'

function fakeClient(test: { ok: boolean; project_name?: string; error?: string }) {
  const calls: string[] = []
  const client = {
    connection: vi.fn(async (id: string) => {
      calls.push(`get ${id}`)
      return { id, name: 'Existing', source_type: 'keboola', config: {} }
    }),
    createConnection: vi.fn(async (name: string) => {
      calls.push(`create ${name}`)
      return { id: 'c1', name, source_type: 'keboola', config: {} }
    }),
    updateConnection: vi.fn(async (id: string, body: { name?: string }) => {
      calls.push(`update ${id} ${body.name ?? ''}`.trim())
      return { id, name: body.name ?? '', source_type: 'keboola', config: {} }
    }),
    storeSecret: vi.fn(async (id: string, _value: string, kind: string) => {
      calls.push(`secret ${id} ${kind}`)
    }),
    testConnection: vi.fn(async () => test),
  }
  return { client: client as unknown as AdminDataSourcesClient, calls }
}

const form = { ...EMPTY_KEBOOLA_FORM, stackUrl: 'https://connection.keboola.com/', token: 't' }

describe('connectKeboola', () => {
  it('creates the row, stores the token and adopts the project name when none was typed', async () => {
    const { client, calls } = fakeClient({ ok: true, project_name: 'Sales' })
    const connected = await connectKeboola(client, form, null)
    expect(connected).toEqual({ id: 'c1', name: 'Sales' })
    expect(calls[0]).toMatch(/^create Untitled project \d+$/)
    expect(calls.slice(1)).toEqual(['secret c1 storage', 'update c1 Sales'])
  })

  it('reuses the saved row on retry and reports the failure with the row id', async () => {
    const { client, calls } = fakeClient({ ok: false, error: 'Invalid access token' })
    const failure = await connectKeboola(client, form, 'c9').catch((e: unknown) => e)
    expect(failure).toBeInstanceOf(ConnectError)
    expect((failure as ConnectError).connectionId).toBe('c9')
    expect((failure as ConnectError).message).toMatch(/token was rejected/)
    expect(calls).not.toContain(expect.stringMatching(/^create/))
  })

  it('offers the detected name when the typed one differs', async () => {
    const { client } = fakeClient({ ok: true, project_name: 'Sales' })
    const connected = await connectKeboola(client, { ...form, name: 'Prod' }, null)
    expect(connected).toEqual({ id: 'c1', name: 'Prod', detectedName: 'Sales' })
  })
})
