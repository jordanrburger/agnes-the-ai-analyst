import { describe, expect, it } from 'vitest'
import type { FlowLane } from '../../patterns/flowLayout'
import { heldBy } from './questionHolder'
import type { RunStep, StepWait } from './types'

const LANE: FlowLane = { id: 'person:checker', label: 'Dana Novak', subtitle: 'Assignee' }

const waiting = (wait: StepWait | null) => ({ waits_for: wait }) as RunStep

describe('heldBy', () => {
  it('names whoever holds an open question now, in the lane it was designed in', () => {
    const name = 'Bo Lindqvist (handed over from Dana Novak)'
    const wait: StepWait = { kind: 'question', who: 'person', name, you: false }
    expect(heldBy(LANE, waiting(wait))).toEqual({ ...LANE, label: name })
  })

  it('keeps the lane as designed when the step waits for nothing or for an approval', () => {
    const approval: StepWait = { kind: 'approval', who: 'person', name: 'Bo', you: false }
    expect(heldBy(LANE, waiting(null))).toBe(LANE)
    expect(heldBy(LANE, waiting(approval))).toBe(LANE)
    expect(heldBy(LANE, undefined)).toBe(LANE)
    expect(heldBy(undefined, waiting(approval))).toBeUndefined()
  })
})
