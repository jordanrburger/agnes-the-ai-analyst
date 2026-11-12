import { describe, expect, it } from 'vitest'
import { ACCESS, accessPage, accessView } from './fixtures'
import {
  accessControlState,
  balanceFacts,
  buyingAgent,
  fundingPerson,
  managerDiffersFromPayer,
  managingPerson,
  mergeAccessPages,
  sharingText,
} from './model'

describe('purchased access model', () => {
  it('keeps one row per access, the newest page winning, in first-seen order', () => {
    const rows = mergeAccessPages([
      accessPage([ACCESS, { ...ACCESS, access_id: 'acc0' }], 2),
      accessPage([
        { ...ACCESS, status: 'revoked' },
        { ...ACCESS, access_id: 'acc2' },
      ]),
    ])
    expect(rows.map((a) => a.access_id)).toEqual(['acc1', 'acc0', 'acc2'])
    expect(rows[0]?.status).toBe('revoked')
  })

  it('never shows an unread balance as zero and says why', () => {
    expect(balanceFacts(ACCESS)).toEqual({
      text: 'Unknown (not read from the merchant yet)',
      observedAt: null,
    })
    expect(
      balanceFacts({ ...ACCESS, balance_observed_at: '2026-10-03T09:00:00Z', balance_usd: '0.50' }),
    ).toEqual({
      text: 'Unknown (the last read at the merchant failed)',
      observedAt: '2026-10-03T09:00:00Z',
    })
    expect(balanceFacts({ ...ACCESS, status: 'revoked' }).text).toBe(
      'Unknown (no active credential at the merchant)',
    )
    expect(
      balanceFacts({
        ...ACCESS,
        balance_status: 'ok',
        balance_usd: '0.000001',
        balance_observed_at: '2026-10-03T09:00:00Z',
      }),
    ).toEqual({ text: '$0.000001', observedAt: '2026-10-03T09:00:00Z' })
  })

  it('names the buying agent and the funding person with their stable ids', () => {
    expect(buyingAgent(ACCESS)).toEqual({
      id: 'agent-research',
      name: 'Research bot',
      deleted: false,
    })
    expect(buyingAgent({ ...ACCESS, buying_agent_name: null })).toEqual({
      id: 'agent-research',
      name: null,
      deleted: true,
    })
    expect(fundingPerson(ACCESS)).toEqual({
      id: 'user-ada',
      name: 'Ada Lovelace',
      email: 'ada@example.com',
      deleted: false,
    })
    expect(
      fundingPerson({ ...ACCESS, funding_user_name: null, funding_user_email: null }).deleted,
    ).toBe(true)
  })

  it('names the manager separately from the payer', () => {
    expect(managerDiffersFromPayer(ACCESS)).toBe(false)
    const shared = {
      ...ACCESS,
      manager_user_id: 'user-bob',
      manager_user_name: 'Bob Builder',
      manager_user_email: 'bob@example.com',
    }
    expect(managerDiffersFromPayer(shared)).toBe(true)
    expect(managingPerson(shared)).toEqual({
      id: 'user-bob',
      name: 'Bob Builder',
      email: 'bob@example.com',
      deleted: false,
    })
    expect(
      managingPerson({ ...shared, manager_user_name: null, manager_user_email: null }).deleted,
    ).toBe(true)
  })

  it('summarises sharing by group name', () => {
    expect(sharingText(ACCESS)).toBe('Groups: Sales, Operations')
    expect(sharingText({ ...ACCESS, sharing: { ...ACCESS.sharing, everyone: true } })).toBe(
      'Everyone',
    )
    expect(sharingText({ ...ACCESS, sharing: { ...ACCESS.sharing, group_ids: [] } })).toBe(
      'Only the buying agent',
    )
    expect(sharingText({ ...ACCESS, sharing: { ...ACCESS.sharing, group_ids: ['gone'] } })).toBe(
      'Groups: a deleted group (gone)',
    )
  })

  it('projects before and after into readable control fields', () => {
    const before = accessControlState(ACCESS, ACCESS.group_names)
    const after = accessControlState(
      accessView(ACCESS, { status: 'revoked', sharing: { ...ACCESS.sharing, locked: false } }),
      ACCESS.group_names,
    )
    expect(before).toMatchObject({ status: 'Active', who_may_call: 'Groups: Sales, Operations' })
    expect(before.sharing_locked).toBe('Yes')
    expect(after).toMatchObject({ status: 'Revoked', sharing_locked: 'No' })
  })
})
