import { describe, expect, it } from 'vitest'
import { withRunStart } from './passes'
import { pathFacts, rerunProblemText, runMark } from './runs'

describe('run words follow D32', () => {
  it('a finished run is Found something, not Finished', () => {
    expect(runMark({ state: 'succeeded', cancel_requested_at: null })).toEqual({
      tone: 'found',
      label: 'Found something',
    })
    expect(runMark({ state: 'cancelled', cancel_requested_at: null }).label).toBe('Stopped')
    expect(runMark({ state: 'failed', cancel_requested_at: null }).label).toBe('Failed')
  })
})

describe('what a test run covered', () => {
  it('names steps by their titles and leaves out empty groups', () => {
    const titles = new Map([['find_part', 'Find the part']])
    expect(
      pathFacts(
        {
          mode: 'test',
          exercised: ['find_part', 'stock_quote'],
          not_exercised: [],
          simulated_writes: [],
          seeded: [],
          deduped: [],
        },
        titles,
      ),
    ).toEqual([{ label: 'Ran', value: 'Find the part, Stock quote' }])
  })
})

describe('why running again from the failed step is not offered', () => {
  it('maps a known code to words and makes an unknown message a sentence', () => {
    expect(
      rerunProblemText({
        code: 'version_changed',
        message:
          'the workflow was activated again or its authority changed after this run; start a new run instead',
      }),
    ).toBe(
      'This run used a version that is not the active one now. Replay it as a test run, or start a new run.',
    )
    expect(
      rerunProblemText({
        code: 'source_in_flight',
        message: 'this run still has 2 steps in flight; wait until it settles',
      }),
    ).toBe('This run still has 2 steps in flight. Wait until it settles.')
  })
})

describe('the start of a run started by hand', () => {
  it('says it was started by hand instead of naming the schedule', () => {
    const nodes = [
      { id: 'n:~trigger', title: 'Runs Mondays at 7:00, Europe/Prague time' },
      { id: 'n:read', title: 'Read the finance data' },
    ]
    expect(withRunStart(nodes, 'n:~trigger', { trigger_kind: 'manual' })[0]?.title).toBe(
      'Started by hand',
    )
    expect(withRunStart(nodes, 'n:~trigger', { trigger_kind: 'schedule' })).toEqual(nodes)
  })
})
