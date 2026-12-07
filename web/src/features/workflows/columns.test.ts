import { describe, expect, it } from 'vitest'
import { ORDERINGS } from './columns'
import type { WorkflowListItem } from './types'

const row = (title: string, created_at: string | null, updated_at: string): WorkflowListItem => ({
  artifact_id: title,
  title,
  created_at,
  updated_at,
  instance: false,
  needs_reactivation: false,
  agent_stopped: false,
  step_count: 0,
  viewer_is_deputy: false,
})

const created = ORDERINGS.find((o) => o.id === 'created')!

describe('workflow orderings', () => {
  it('offers Created, newest first, after the default', () => {
    expect(ORDERINGS.map((o) => o.label)).toEqual(['Running first', 'Name', 'Created', 'Next run'])
    const rows = [
      row('Old', '2026-01-01T00:00:00Z', '2026-12-01T00:00:00Z'),
      row('New', '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z'),
    ]
    expect([...rows].sort(created.compare).map((r) => r.title)).toEqual(['New', 'Old'])
  })

  it('falls back to the last change when the creation date is missing, then to the name', () => {
    const rows = [
      row('B', null, '2026-05-01T00:00:00Z'),
      row('A', '2026-05-01T00:00:00Z', '2026-06-01T00:00:00Z'),
      row('C', '2026-08-01T00:00:00Z', '2026-08-01T00:00:00Z'),
    ]
    expect([...rows].sort(created.compare).map((r) => r.title)).toEqual(['C', 'A', 'B'])
  })
})
