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

function fakeClient(options: { policiesOff?: boolean; refuse?: string } = {}) {
  let off = options.policiesOff ?? false
  const calls: string[] = []
  const client = {
    registry: vi.fn(async () => []),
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
      off = false
      calls.push('enable policies')
    }),
    packages: vi.fn(async () => []),
    createPackage: vi.fn(async () => {
      calls.push('create package')
      return 'pkg-1'
    }),
    addTable: vi.fn(async (_pkg: string, id: string) => {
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
})
