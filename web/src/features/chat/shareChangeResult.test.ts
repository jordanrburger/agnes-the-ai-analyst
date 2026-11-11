import { describe, expect, it } from 'vitest'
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

const now = {
  resource_type: 'artifact',
  resource_id: 'a1',
  visibility: 'shared',
  share_generation: 7,
  group_ids: ['g-sales', 'g-ops'],
  levels: { 'g-sales': 'manage', 'g-ops': 'contribute' },
  users: [
    { user_id: 'u1', email: 'Pavel@x.com', level: 'read', ended: false },
    { user_id: 'u2', email: 'dana@x.com', level: 'read', ended: false },
  ],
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
})
