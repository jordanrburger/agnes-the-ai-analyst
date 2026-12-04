import { describe, expect, it } from 'vitest'
import type { NotificationItem } from './api'
import { FOR_YOU, FROM_AGENTS, NEEDS_FIXING, defaultInboxDisplay, groupRows } from './display'

const row = (
  id: string,
  kind: string,
  extra: Partial<NotificationItem> = {},
): NotificationItem => ({
  id,
  kind,
  title: id,
  reason: 'r',
  created_at: `2026-11-2${id.length}T08:00:00Z`,
  needs_you: true,
  upkeep: false,
  resolved_by_you: false,
  ...extra,
})

describe('admin Inbox sections', () => {
  it('lists your own items first and shared admin work after them, in Needs fixing', () => {
    const rows = [
      row('problem', 'service_problem', { upkeep: true }),
      row('access', 'artifact_access_request'),
      row('signal', 'app_notice_needs_you'),
    ]
    const groups = groupRows(rows, defaultInboxDisplay('needs_you'), () => false, new Date(), {
      sections: true,
    })
    expect(groups.map((g) => [g.label, g.rows.map((r) => r.id).sort()])).toEqual([
      [FOR_YOU, ['access', 'signal']],
      [NEEDS_FIXING, ['problem']],
    ])
  })
})

describe('agent flags in Needs you', () => {
  const flag = (id: string, blocks = false) => ({
    item: row(id, 'agent_flag', { target_id: `flag_${id}` }),
    blocks,
  })
  const blocksOf =
    (rows: { item: NotificationItem; blocks: boolean }[]) => (item: NotificationItem) =>
      rows.find((r) => r.item.id === item.id)?.blocks ? ('blocks' as const) : null

  it('puts agent flags in their own section after your other items', () => {
    const flags = [flag('a'), flag('bb')]
    const rows = [row('ask', 'agent_question'), ...flags.map((f) => f.item)]
    const groups = groupRows(rows, defaultInboxDisplay('needs_you'), () => false, new Date(), {
      sections: false,
      severity: blocksOf(flags),
    })
    expect(groups.map((g) => g.label)).toEqual([FOR_YOU, FROM_AGENTS])
    expect(groups[1]!.rows.map((r) => r.id)).toEqual(['bb', 'a'])
  })

  it('lifts the section above everything and its blockers to the top when one blocks the close', () => {
    const flags = [flag('a'), flag('bb', true)]
    const rows = [row('ask', 'agent_question'), ...flags.map((f) => f.item)]
    const groups = groupRows(rows, defaultInboxDisplay('needs_you'), () => false, new Date(), {
      sections: false,
      severity: blocksOf(flags),
    })
    expect(groups.map((g) => g.label)).toEqual([FROM_AGENTS, FOR_YOU])
    expect(groups[0]!.rows.map((r) => r.id)).toEqual(['bb', 'a'])
  })

  it('keeps one plain list when no agent flag is open', () => {
    const groups = groupRows(
      [row('ask', 'agent_question')],
      defaultInboxDisplay('needs_you'),
      () => false,
      new Date(),
      {
        sections: false,
        severity: () => undefined,
      },
    )
    expect(groups).toEqual([
      { key: 'all', label: null, rows: [expect.objectContaining({ id: 'ask' })] },
    ])
  })
})
