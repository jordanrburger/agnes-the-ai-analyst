import { describe, expect, it } from 'vitest'
import type { HandoverApi } from './api'
import { runReassign } from './runReassign'

const result = (artifact_id: string, outcome: string) => ({
  artifact_id,
  outcome,
  title: artifact_id,
  title_hidden: false,
  details_hidden: false,
  warnings: [],
})

describe('runReassign', () => {
  it('counts an artifact once by its final outcome when it was re-sent after not_attempted', async () => {
    const pages = [
      {
        results: [result('a1', 'moved'), result('a2', 'not_attempted')],
        moved: 1,
        already_owned: 0,
        skipped: 1,
        failed: 0,
        remaining_owned: 1,
        next_after: null,
      },
      {
        results: [result('a2', 'moved')],
        moved: 1,
        already_owned: 0,
        skipped: 0,
        failed: 0,
        remaining_owned: 0,
        next_after: null,
      },
    ]
    const client = { reassign: async () => pages.shift() } as unknown as HandoverApi
    const run = await runReassign(client, { from: 'u1', to: 'u2', ids: ['a1', 'a2'] })
    expect(run.moved).toBe(2)
    expect(run.skipped).toBe(0)
    expect(run.results.map((r) => r.artifact_id)).toEqual(['a1', 'a2'])
    expect(run.remaining).toBe(0)
  })
})
