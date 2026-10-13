import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { TRANSCRIPT_EVENTS, TRANSCRIPT_TURN_COSTS } from './fixtures/transcript'
import { buildTurns, toolRuns } from './transcript'
import { TranscriptView } from './TranscriptView'

describe('buildTurns', () => {
  it('groups events into prompt turns and pairs each call with its result', () => {
    const turns = buildTurns(TRANSCRIPT_EVENTS)
    expect(turns.map((t) => [t.key, t.index])).toEqual([
      ['_start', 0],
      ['u1', 1],
      ['u2', 2],
    ])
    const first = turns[1]!
    expect(first.prompt).toBe('How many orders did we ship last week, by **region**?')
    expect(first.toolCount).toBe(3)
    expect(first.errorCount).toBe(1)
    expect(first.tokens).toBe(1200 + 80 + 30000 + 1500 + 140 + 31000)
    expect(first.wallMs).toBe(15000)
    const runs = toolRuns(first.cards)
    expect(runs.map((r) => r.type)).toEqual(['card', 'card', 'run', 'card'])
    const run = runs[2]!
    expect(
      run.type === 'run' && run.cards.map((c) => [c.call?.tool_use_id, c.result?.text]),
    ).toEqual([
      ['call-1', 'order_id VARCHAR\nshipped_at TIMESTAMP\nregion VARCHAR'],
      ['call-2', 'Catalog Error: Table with name order does not exist!'],
      ['call-3', 'EMEA  412\nAMER  388\nAPAC  97'],
    ])
    const last = turns[2]!.cards[1]!
    expect(last.group === 'tool' ? last.result : 'text').toBeNull()
  })

  it('keeps a result whose call is missing as its own card', () => {
    const turns = buildTurns([
      { kind: 'tool_result', tool_use_id: 'gone', is_error: false, text: 'orphan' },
    ])
    expect(turns).toHaveLength(1)
    const card = turns[0]!.cards[0]!
    expect(card.group === 'tool' ? card.call : 'text').toBeNull()
  })
})

describe('TranscriptView', () => {
  it('opens the last turn, expands all and hides tool calls on request', () => {
    render(<TranscriptView events={TRANSCRIPT_EVENTS} turnCosts={TRANSCRIPT_TURN_COSTS} />)
    expect(screen.queryByText('I will look up the orders table first.')).toBeNull()
    expect(screen.getByText(/1 tool call: mcp__agnes__query/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Expand all' }))
    expect(screen.getByText('I will look up the orders table first.')).toBeInTheDocument()
    expect(screen.getByText('3 tool calls, 1 failed: Bash')).toBeInTheDocument()
    expect(screen.getByText('$0.04')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('switch', { name: 'Show tool calls' }))
    expect(screen.queryByText('3 tool calls, 1 failed: Bash')).toBeNull()
  })

  it('shows the empty state for a transcript with no events', () => {
    render(<TranscriptView events={[]} />)
    expect(screen.getByText('This transcript has no messages.')).toBeInTheDocument()
  })
})
