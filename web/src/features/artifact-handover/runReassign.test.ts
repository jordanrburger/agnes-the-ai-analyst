import { describe, expect, it } from 'vitest'
import type { HandoverApi } from './api'
import { mergeRuns, runReassign } from './runReassign'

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

  it('keeps unconfirmed artifacts when a later request fails, and a retry fills them in', async () => {
    const pages: unknown[] = [
      {
        results: [result('a', 'moved'), result('b', 'not_attempted'), result('c', 'not_attempted')],
        moved: 1,
        already_owned: 0,
        skipped: 2,
        failed: 0,
        remaining_owned: 2,
        next_after: null,
      },
      new Error('network'),
    ]
    const client = {
      reassign: async () => {
        const page = pages.shift()
        if (page instanceof Error) throw page
        return page
      },
    } as unknown as HandoverApi
    const first = await runReassign(client, { from: 'u1', to: 'u2', ids: ['a', 'b', 'c'] })
    expect(first.error).toBeTruthy()
    expect(first.unresolved).toEqual(['b', 'c'])
    const retryClient = {
      reassign: async () => ({
        results: [result('b', 'already_owned'), result('c', 'moved')],
        moved: 1,
        already_owned: 1,
        skipped: 0,
        failed: 0,
        remaining_owned: 0,
        next_after: null,
      }),
    } as unknown as HandoverApi
    const second = await runReassign(retryClient, { from: 'u1', to: 'u2', ids: first.unresolved })
    const merged = mergeRuns(first, second, false)
    expect(merged.results.map((r) => [r.artifact_id, r.outcome])).toEqual([
      ['a', 'moved'],
      ['b', 'already_owned'],
      ['c', 'moved'],
    ])
    expect(merged.moved).toBe(2)
    expect(merged.unresolved).toEqual([])
    expect(merged.error).toBeUndefined()
  })

  it('sends no further request once stopped', async () => {
    let calls = 0
    const client = {
      reassign: async () => {
        calls += 1
        return {
          results: [result(`a${calls}`, 'moved')],
          moved: 1,
          already_owned: 0,
          skipped: 0,
          failed: 0,
          remaining_owned: 5,
          next_after: `a${calls}`,
        }
      },
    } as unknown as HandoverApi
    let stop = false
    const run = await runReassign(client, { from: 'u1', to: 'u2', ids: null }, () => {
      const now = stop
      stop = true
      return now
    })
    expect(calls).toBe(1)
    expect(run.moved).toBe(1)
  })

  it('derives merged counts from the outcomes and flags a drain retry after a lost answer', () => {
    const base = {
      moved: 0,
      alreadyOwned: 0,
      skipped: 0,
      failed: 0,
      remaining: 1,
      unresolved: [],
    }
    const previous = {
      ...base,
      results: [result('a', 'trashed'), result('b', 'new_owner_inactive')],
      error: 'network',
    }
    const next = { ...base, remaining: 0, results: [result('c', 'moved')] }
    const merged = mergeRuns(previous, next, true)
    expect([merged.moved, merged.skipped, merged.failed]).toEqual([1, 1, 1])
    expect(merged.error).toBeTruthy()
    expect(mergeRuns(previous, next, false).error).toBeUndefined()
  })
})
