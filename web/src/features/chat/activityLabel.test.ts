import { describe, expect, it } from 'vitest'
import { activityLabel, activityMoment } from './activityLabel'

describe('activityMoment', () => {
  it('matches the orb to what the agent is doing', () => {
    expect(activityMoment({ kind: 'starting', tool: null })).toBe('connecting')
    expect(activityMoment({ kind: 'tool_input', tool: 'mcp__agnes__query' })).toBe('searching')
    expect(activityMoment(null)).toBe('thinking')
  })

  it('keeps the words the orb is labelled with', () => {
    expect(activityLabel({ kind: 'starting', tool: null })).toBe('Thinking…')
    expect(activityLabel(null)).toBe('Thinking…')
    expect(activityLabel({ kind: 'tool_input', tool: 'mcp__agnes__query' })).toBe(
      'Looking up data…',
    )
    expect(activityLabel({ kind: 'tool_input', tool: 'mcp__agnes__catalog' })).toBe(
      'Checking which data is available…',
    )
    expect(activityLabel({ kind: 'tool_input', tool: 'Bash' })).toBe('Thinking…')
    expect(activityLabel({ kind: 'tool_input', tool: 'mcp__agnes__server_info' })).toBe('Thinking…')
    expect(
      activityLabel({ kind: 'tool_input', tool: 'mcp__agnes-foundation__workflow_edit_preview' }),
    ).toBe('Drafting the change…')
    expect(
      activityLabel({ kind: 'tool_input', tool: 'mcp__agnes-foundation__workflow_show' }),
    ).toBe('Reading the workflow…')
  })
})
