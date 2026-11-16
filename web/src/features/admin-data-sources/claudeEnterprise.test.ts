import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  CE_TABLES,
  EMPTY_CE_FORM,
  checkCeForm,
  ownRowsPolicy,
  provisionClaudeEnterprise,
} from './claudeEnterprise'
import type { AdminDataSourcesClient } from './api'

function fakeClient(
  options: {
    policiesOff?: boolean
    refuse?: string
    existing?: Record<string, unknown>[]
    refuseAdd?: string
    cannotEnable?: boolean
  } = {},
) {
  let off = options.policiesOff ?? false
  const calls: string[] = []
  const client = {
    registry: vi.fn(async () => options.existing ?? []),
    register: vi.fn(async (body: { name: string }) => {
      calls.push(`register ${body.name}`)
      return { id: `id-${body.name}` }
    }),
    setAccessPolicy: vi.fn(async (id: string) => {
      if (id === options.refuse) throw new ApiError('refused', 422, [], { error: 'refused' })
      if (off)
        throw new ApiError('off', 422, [], { error: 'access_policies_disabled: not enabled' })
      calls.push(`policy ${id}`)
    }),
    enableAccessPolicies: vi.fn(async () => {
      if (options.cannotEnable) throw new ApiError('forbidden', 403)
      off = false
      calls.push('enable policies')
    }),
    packages: vi.fn(async () => []),
    createPackage: vi.fn(async () => {
      calls.push('create package')
      return 'pkg-1'
    }),
    addTable: vi.fn(async (_pkg: string, id: string) => {
      if (id === options.refuseAdd) throw new ApiError('boom', 500)
      calls.push(`add ${id}`)
    }),
    sync: vi.fn(async () => {
      calls.push('sync')
    }),
  }
  return { client: client as unknown as AdminDataSourcesClient, calls }
}

describe('claude enterprise form', () => {
  it('needs a key only when none is stored', () => {
    expect(checkCeForm(EMPTY_CE_FORM, false)).toMatch(/key/)
    expect(checkCeForm(EMPTY_CE_FORM, true)).toBeNull()
  })

  it('refuses day counts outside the allowed range', () => {
    expect(checkCeForm({ ...EMPTY_CE_FORM, apiKey: 'k', backfillDays: '0' }, false)).toMatch(
      /1 to 365/,
    )
    expect(checkCeForm({ ...EMPTY_CE_FORM, apiKey: 'k', refreshDays: '40' }, false)).toMatch(
      /1 to 31/,
    )
  })

  it('writes the row rule on the caller email', () => {
    expect(ownRowsPolicy('t')).toBe('SELECT * FROM t WHERE email = lower($user_email)')
  })
})

describe('provisionClaudeEnterprise', () => {
  it('registers, secures, bundles and syncs in that order', async () => {
    const { client, calls } = fakeClient()
    const setup = await provisionClaudeEnterprise(client, 'conn', true)
    expect(setup.problems).toEqual([])
    expect(setup.packageId).toBe('pkg-1')
    expect(setup.policiesEnabledNow).toBe(false)
    const first = CE_TABLES[0].name
    expect(calls.indexOf(`register ${first}`)).toBeLessThan(calls.indexOf(`policy id-${first}`))
    expect(calls.indexOf(`policy id-${first}`)).toBeLessThan(calls.indexOf('create package'))
    expect(calls.at(-1)).toBe('sync')
  })

  it('switches row rules on when they are off, then retries', async () => {
    const { client, calls } = fakeClient({ policiesOff: true })
    const setup = await provisionClaudeEnterprise(client, 'conn', true)
    expect(setup.policiesEnabledNow).toBe(true)
    expect(calls).toContain('enable policies')
    expect(setup.packageId).toBe('pkg-1')
  })

  it('leaves the package out when asked', async () => {
    const { client, calls } = fakeClient()
    const setup = await provisionClaudeEnterprise(client, 'conn', false)
    expect(setup.packageId).toBeNull()
    expect(calls.some((c) => c.startsWith('policy'))).toBe(false)
    expect(calls.at(-1)).toBe('sync')
  })

  it('lists only the tables that got a row rule', async () => {
    const { client } = fakeClient({ refuse: `id-${CE_TABLES[0].name}` })
    const setup = await provisionClaudeEnterprise(client, 'conn', true)
    expect(setup.secured).toEqual([CE_TABLES[1].name])
    expect(setup.problems).toHaveLength(1)
  })

  it('refuses a same-named table that is not a Claude Enterprise table', async () => {
    const name = CE_TABLES[0].name
    const { client } = fakeClient({ existing: [{ id: name, source_type: 'keboola' }] })
    const setup = await provisionClaudeEnterprise(client, 'conn', true)
    expect(setup.tables).not.toContain(name)
    expect(setup.problems[0]).toMatch(/not a Claude Enterprise table/)
    expect(client.setAccessPolicy).not.toHaveBeenCalledWith(
      name,
      expect.anything(),
      expect.anything(),
    )
  })

  it('keeps a row rule the admin already set', async () => {
    const name = CE_TABLES[0].name
    const { client } = fakeClient({
      existing: [{ id: name, source_type: 'claude_enterprise', access_policy_sql: 'SELECT 1' }],
    })
    const setup = await provisionClaudeEnterprise(client, 'conn', true)
    expect(client.setAccessPolicy).not.toHaveBeenCalledWith(
      name,
      expect.anything(),
      expect.anything(),
    )
    expect(setup.problems.some((p) => p.includes('kept'))).toBe(true)
  })

  it('does not count a table the package refused', async () => {
    const { client } = fakeClient({ refuseAdd: `id-${CE_TABLES[1].name}` })
    const setup = await provisionClaudeEnterprise(client, 'conn', true)
    expect(setup.bundled).toEqual([CE_TABLES[0].name])
  })

  it('tells an ordinary admin that a super admin must switch row rules on', async () => {
    const { client } = fakeClient({ policiesOff: true, cannotEnable: true })
    const setup = await provisionClaudeEnterprise(client, 'conn', true)
    expect(setup.problems[0]).toMatch(/super admin/)
    expect(setup.packageId).toBeNull()
  })
})
