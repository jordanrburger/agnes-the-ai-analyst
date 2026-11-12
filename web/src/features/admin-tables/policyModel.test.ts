import { describe, expect, it } from 'vitest'
import {
  compileBody,
  moveTier,
  policyAuditRows,
  previewTable,
  tierProblem,
  tierRevealOptions,
} from './policyModel'

describe('policy model', () => {
  it('turns rules and masks into the compile body, dropping half-filled rows', () => {
    const body = compileBody(
      [
        { column: 'cost_center', op: 'in_caller_groups', value: '' },
        { column: 'region', op: 'in', value: 'EU, US ,' },
        { column: 'owner', op: 'eq', value: '  ' },
      ],
      'or',
      [
        { column: 'email', mask: 'email_partial', groups: 'Finance', tiers: [], fallback: '' },
        {
          column: 'ssn',
          mask: 'tiered',
          tiers: [
            { groups: ['HR'], reveal: 'show' },
            { groups: ['Support'], reveal: 'last4' },
          ],
          groups: '',
          fallback: 'nullify',
        },
        {
          column: 'phone',
          mask: 'tiered',
          tiers: [{ groups: [], reveal: 'show' }],
          groups: '',
          fallback: 'nullify',
        },
        { column: 'note', mask: 'hide', groups: 'ignored', tiers: [], fallback: '' },
      ],
    )
    expect(body).toEqual({
      row_combine: 'or',
      row_rules: [
        { column: 'cost_center', op: 'in_caller_groups' },
        { column: 'region', op: 'in', value: ['EU', 'US'] },
      ],
      column_masks: {
        email: { choice: 'email_partial', groups: ['Finance'] },
        ssn: {
          choice: 'tiered',
          tiers: [
            { groups: ['HR'], reveal: 'show' },
            { groups: ['Support'], reveal: 'last4' },
          ],
          default: 'nullify',
        },
        note: 'hide',
      },
    })
  })

  it('refuses a tiered mask with no tiers or a tier without a group, and reorders tiers', () => {
    expect(tierProblem([])).toMatch(/at least one tier/)
    expect(tierProblem([{ groups: [], reveal: 'show' }])).toMatch(/at least one group/)
    expect(tierProblem([{ groups: ['HR'], reveal: 'show' }])).toBeNull()
    const numeric = { name: 'n', type: 'INTEGER', pii: false, samples: [], distinct: null }
    expect(
      tierProblem([{ groups: ['HR'], reveal: 'last4' }], tierRevealOptions(numeric, false)),
    ).not.toBeNull()
    const tiers = [
      { groups: ['HR'], reveal: 'show' },
      { groups: ['Support'], reveal: 'last4' },
    ]
    expect(moveTier(tiers, 1, -1).map((t) => t.groups[0])).toEqual(['Support', 'HR'])
    expect(moveTier(tiers, 0, -1)).toEqual(tiers)
  })

  it('marks changed cells and counts sample rows the persona loses', () => {
    const table = previewTable({
      columns: [
        { name: 'id', hidden: false },
        { name: 'email', hidden: false },
        { name: 'ssn', hidden: true },
      ],
      base_sample_rows: [
        { id: 1, email: 'a@x.io', ssn: '1' },
        { id: 2, email: 'b@x.io', ssn: '2' },
        { id: 3, email: 'c@x.io', ssn: '3' },
      ],
      sample_rows: [
        { id: 1, email: 'a*@x.io' },
        { id: 3, email: 'c@x.io' },
      ],
      base_sample_comparable: true,
      rows_visible: 2,
      rows_total: 3,
    })
    expect(table.columns).toEqual(['id', 'email', 'ssn'])
    expect(table.rows).toEqual([
      [1, 'a*@x.io', '—'],
      [2, 'b@x.io', '—'],
      [3, 'c@x.io', '—'],
    ])
    expect(table.dropped).toBe(1)
    expect([...table.removedRows]).toEqual([1])
    expect([...table.hiddenColumns]).toEqual([2])
    expect([...table.changed]).toEqual(['0:1'])
  })

  it('strikes the row the policy dropped when raw rows share values, past the tenth row too', () => {
    const base = Array.from({ length: 15 }, (_, n) => ({ id: n, region: n < 2 ? 'eu' : 'us' }))
    const table = previewTable({
      columns: [
        { name: 'id', hidden: false },
        { name: 'region', hidden: false },
      ],
      base_sample_rows: base,
      sample_rows: base.filter((row) => row.id !== 0 && row.id !== 12),
      base_sample_comparable: true,
      rows_visible: 13,
      rows_total: 15,
    })
    expect(table.rows).toHaveLength(15)
    expect([...table.removedRows]).toEqual([0, 12])
    expect(table.changed.size).toBe(0)
  })

  it('keeps a row whose every visible value is masked instead of calling it hidden', () => {
    const table = previewTable({
      columns: [{ name: 'email', hidden: false }],
      base_sample_rows: [{ email: 'a@x.io' }],
      sample_rows: [{ email: 'a*****@x.io' }],
      base_sample_comparable: true,
      rows_visible: 1,
      rows_total: 1,
    })
    expect(table.dropped).toBe(0)
    expect([...table.changed]).toEqual(['0:0'])
  })

  it('shows one audit row per policy save even when both action families recorded it', () => {
    const rows = policyAuditRows(
      [
        {
          id: 'a',
          action: 'access_policy.set',
          user_id: 'u1',
          timestamp: '2026-10-20T10:00:00.500Z',
        },
      ],
      [
        {
          id: 'b',
          action: 'update_table',
          user_id: 'u1',
          timestamp: '2026-10-20T10:00:00.400Z',
          params: { updated_fields: ['access_policy_sql'] },
        },
        {
          id: 'c',
          action: 'update_table',
          user_id: 'u1',
          timestamp: '2026-10-01T09:00:00Z',
          params: { updated_fields: ['access_policy_note'] },
        },
        {
          id: 'd',
          action: 'update_table',
          user_id: 'u1',
          timestamp: '2026-10-20T10:00:03Z',
          params: { updated_fields: ['access_policy_sql'] },
        },
      ],
    )
    expect(rows.map((row) => row.id)).toEqual(['d', 'a', 'c'])
  })
})
