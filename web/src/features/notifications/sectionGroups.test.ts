import { describe, expect, it } from 'vitest'
import type { NotificationItem } from './api'
import { FOR_YOU, NEEDS_FIXING, defaultInboxDisplay, groupRows } from './display'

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
