import { describe, expect, it } from 'vitest'
import type { ShareState } from './artifactsApi'
import type { ToolPart } from './model'
import { revertShares, shareChangeOf } from './shareChangeResult'

const shared = (undo: unknown): ToolPart => ({
  type: 'tool',
  tool: 'mcp__agnes__artifact_share',
  tool_use_id: 't1',
  state: 'output-available',
  args: {},
  result: { content: [{ type: 'text', text: JSON.stringify({ resource_id: 'a1', undo }) }] },
})

const undo = {
  artifact_id: 'a1',
  groups: [{ id: 'g-sales', name: 'Sales', before: 'read', after: 'manage' }],
  users: [
    { email: 'pavel@x.com', name: 'Pavel', before: null, after: 'read' },
    { email: 'dana@x.com', name: 'Dana', before: 'read', after: 'read' },
  ],
}

const pavel = { user_id: 'u1', email: 'Pavel@x.com', level: 'read', ended: false }
const danaNow = { user_id: 'u2', email: 'dana@x.com', level: 'read', ended: false }

const now: ShareState = {
  resource_type: 'artifact',
  resource_id: 'a1',
  visibility: 'shared',
  share_generation: 7,
  group_ids: ['g-sales', 'g-ops'],
  levels: { 'g-sales': 'manage', 'g-ops': 'contribute' },
  users: [pavel, danaNow],
}

describe('share change undo', () => {
  it('lists only what changed and puts the earlier levels back, leaving everything else', () => {
    const change = shareChangeOf(shared(undo))
    expect(change?.groups.map((g) => g.key)).toEqual(['g-sales'])
    expect(change?.users.map((u) => u.key)).toEqual(['pavel@x.com'])
    expect(revertShares(now, change!)).toEqual({
      confirm_broad_share: false,
      expected_share_generation: 7,
      group_ids: ['g-sales', 'g-ops'],
      levels: { 'g-ops': 'contribute' },
      users: [{ email: 'dana@x.com', level: 'read' }],
    })
  })

  it('removes a group that had no access and refuses once someone changed it since', () => {
    const change = shareChangeOf(
      shared({ artifact_id: 'a1', groups: [{ id: 'g-new', before: null, after: 'read' }] }),
    )!
    expect(revertShares({ ...now, group_ids: ['g-new'], levels: {} }, change)).toEqual({
      confirm_broad_share: false,
      expected_share_generation: 7,
      group_ids: [],
      levels: {},
      remove_group_ids: ['g-new'],
    })
    expect(revertShares({ ...now, group_ids: [], levels: {} }, change)).toBe('changed')
    expect(shareChangeOf(shared(undefined))).toBeNull()
    expect(shareChangeOf(shared({ ...undo, restorable: false }))?.restorable).toBe(false)
  })

  it('lists an end-only change and puts each earlier end back without touching roles', () => {
    const old = '2026-11-30T00:00:00Z'
    const next = '2026-12-31T00:00:00Z'
    const ops = { id: 'g-ops', before: 'contribute', after: 'contribute' }
    const everyone = { id: 'everyone', name: 'Everyone', before: null, after: null }
    const dana = { email: 'dana@x.com', before: 'read', after: 'read' }
    const change = shareChangeOf(
      shared({
        artifact_id: 'a1',
        groups: [
          { ...ops, ends_before: old, ends_after: next },
          { ...everyone, ends_before: null, ends_after: next },
        ],
        users: [{ ...dana, ends_before: null, ends_after: next }],
      }),
    )!
    expect(change.groups.map((g) => g.key)).toEqual(['g-ops', 'everyone'])
    expect(change.users.map((u) => u.key)).toEqual(['dana@x.com'])
    const current: ShareState = {
      ...now,
      users: [{ ...danaNow, ends_at: next }, pavel],
      group_ends: {
        'g-ops': { ends_at: next, ended: false },
        everyone: { ends_at: next, ended: false },
      },
    }
    expect(revertShares(current, change)).toEqual({
      confirm_broad_share: false,
      expected_share_generation: 7,
      group_ends_at: { 'g-ops': old, everyone: null },
      users: [
        { email: 'dana@x.com', level: 'read', ends_at: null },
        { email: 'Pavel@x.com', level: 'read' },
      ],
    })
    expect(revertShares({ ...current, group_ends: {} }, change)).toBe('changed')
  })

  it('refuses to restore an end on a group whose access was removed since', () => {
    const change = shareChangeOf(
      shared({
        artifact_id: 'a1',
        groups: [
          { id: 'g-ops', before: 'read', after: 'read', ends_before: '2026-12-31T00:00:00Z' },
        ],
      }),
    )!
    expect(revertShares({ ...now, group_ids: ['g-ops'], levels: {} }, change)).not.toBe('changed')
    expect(revertShares({ ...now, group_ids: [], levels: {} }, change)).toBe('changed')
  })

  it('undoes a new Everyone share with an end by removing the share', () => {
    const change = shareChangeOf(
      shared({
        artifact_id: 'a1',
        groups: [
          { id: 'everyone', before: null, after: 'read', ends_after: '2026-12-31T00:00:00Z' },
        ],
      }),
    )!
    const current: ShareState = {
      ...now,
      group_ids: ['everyone'],
      levels: {},
      group_ends: { everyone: { ends_at: '2026-12-31T00:00:00Z', ended: false } },
    }
    expect(revertShares(current, change)).toEqual({
      confirm_broad_share: false,
      expected_share_generation: 7,
      group_ids: [],
      levels: {},
      remove_group_ids: ['everyone'],
    })
  })
})
