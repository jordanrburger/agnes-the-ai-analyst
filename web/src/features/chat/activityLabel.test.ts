import { describe, expect, it } from 'vitest'
import { activityLabel, activityMoment } from './activityLabel'

describe('activityMoment', () => {
  it('matches the orb to what the agent is doing', () => {
    expect(activityMoment({ kind: 'starting', tool: null })).toBe('connecting')
    expect(activityMoment({ kind: 'tool_input', tool: 'mcp__agnes__query' })).toBe('searching')
    expect(activityMoment(null)).toBe('thinking')
  })

  it('keeps the words the orb is labelled with', () => {
    expect(activityLabel({ kind: 'starting', tool: null })).toBe('Getting the agent ready…')
    expect(activityLabel(null)).toBe('Thinking…')
  })
})
