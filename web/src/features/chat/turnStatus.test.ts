import { describe, expect, it } from 'vitest'
import type { ServerFrame } from '../../api/chatFrames'
import { BUDGET_REACHED_LINE, frameLine } from './turnStatus'

describe('frameLine', () => {
  it('says the tool budget was reached on the status line, like the Jinja chat', () => {
    const frame: ServerFrame = {
      type: 'confirmation_required',
      budget: 25,
      reason: 'tool_call_budget',
    }
    expect(frameLine(frame)).toEqual({ text: BUDGET_REACHED_LINE, tone: 'warn' })
  })

  it('leaves the status line alone for other frames', () => {
    expect(frameLine({ type: 'done' })).toBeUndefined()
  })
})
