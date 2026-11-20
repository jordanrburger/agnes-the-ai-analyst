import { describe, expect, it } from 'vitest'
import type { HomePin } from './api'
import { artifactStarters, STARTERS_SHOWN } from './artifactStarters'

const pin = (query_name: string, available = true, query_description: string | null = null) =>
  ({
    id: query_name,
    artifact_id: 'a',
    kind: 'artifact',
    position: 0,
    query_name,
    query_description,
    available,
  }) as HomePin

describe('Artifacts to start with', () => {
  it('builds the first ideas from the numbers you follow, then fills in general ones', () => {
    const starters = artifactStarters([
      pin('monthly_recurring_revenue'),
      pin('churned_accounts', true, 'Churned accounts'),
      pin('active_customers'),
    ])
    expect(starters).toHaveLength(STARTERS_SHOWN)
    expect(starters.map((s) => s.label)).toEqual([
      'Weekly update on Monthly recurring revenue',
      'Weekly update on Churned accounts',
      'One page of our key numbers',
    ])
    expect(starters[0]!.prompt).toContain('Monthly recurring revenue')
  })

  it('skips numbers that are gone and offers general ideas to someone who follows none', () => {
    expect(artifactStarters([pin('removed', false)]).map((s) => s.id)).toEqual([
      'key-numbers',
      'what-changed',
      'weekly-update',
    ])
  })

  it('never offers the same number twice', () => {
    const labels = artifactStarters([pin('nrr', true, 'NRR'), pin('nrr_2', true, 'NRR')]).map(
      (s) => s.label,
    )
    expect(new Set(labels).size).toBe(labels.length)
  })
})
