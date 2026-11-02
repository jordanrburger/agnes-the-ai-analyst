import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { TRANSCRIPT_EVENTS, TRANSCRIPT_TURN_COSTS } from './fixtures/transcript'
import {
  buildTurns,
  errorEventKeys,
  locateEvent,
  toolRuns,
  type TranscriptEvent,
} from './transcript'

const turnCountOf = (events: readonly TranscriptEvent[]) => buildTurns(events).length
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
  const openTurns = () => screen.queryAllByRole('button', { expanded: true })
  const turnCount = buildTurns(TRANSCRIPT_EVENTS).length
  const firstTool = TRANSCRIPT_EVENTS.find((ev) => ev.kind === 'tool_use')!.tool_name!
  const earlier = TRANSCRIPT_EVENTS.slice(
    0,
    TRANSCRIPT_EVENTS.findIndex((ev) => ev.kind === 'text' && ev.uuid === 'u2'),
  )

  it('opens the last turn, expands all and hides tool calls on request', () => {
    render(<TranscriptView events={TRANSCRIPT_EVENTS} turnCosts={TRANSCRIPT_TURN_COSTS} />)
    expect(openTurns()).toHaveLength(1)
    expect(screen.queryByText('I will look up the orders table first.')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Expand all' }))
    expect(openTurns()).toHaveLength(turnCount)
    expect(screen.getByText('I will look up the orders table first.')).toBeInTheDocument()
    const toolRunLabels = () =>
      screen.queryAllByRole('button', { name: new RegExp(`calls?.*: ${firstTool}`) })
    expect(toolRunLabels()).not.toHaveLength(0)
    fireEvent.click(screen.getByRole('switch', { name: 'Show tool calls' }))
    expect(toolRunLabels()).toHaveLength(0)
  })

  it('opens a turn that arrives on a later render', () => {
    const { rerender } = render(<TranscriptView events={earlier} />)
    expect(openTurns()[0]).not.toHaveTextContent('Thanks, and the week before?')
    rerender(<TranscriptView events={TRANSCRIPT_EVENTS} />)
    expect(openTurns()).toHaveLength(1)
    expect(openTurns()[0]).toHaveTextContent('Thanks, and the week before?')
  })

  it('keeps a turn that arrives after Collapse all closed', () => {
    const { rerender } = render(<TranscriptView events={earlier} />)
    fireEvent.click(screen.getByRole('button', { name: 'Collapse all' }))
    rerender(<TranscriptView events={TRANSCRIPT_EVENTS} />)
    expect(openTurns()).toHaveLength(0)
  })

  it('shows the empty state for a transcript with no events', () => {
    render(<TranscriptView events={[]} emptyText="nothing here" />)
    expect(screen.getByText('nothing here')).toBeInTheDocument()
  })
})

describe('TranscriptView tools for debugging a session', () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = () => undefined
  })
  afterEach(() => window.history.replaceState(null, '', window.location.pathname))

  it('jumps to the next failed call and focuses it', async () => {
    const failing = errorEventKeys(buildTurns(TRANSCRIPT_EVENTS))
    render(<TranscriptView events={TRANSCRIPT_EVENTS} turnCosts={TRANSCRIPT_TURN_COSTS} />)
    fireEvent.click(screen.getByRole('button', { name: `Next error (${failing.length})` }))
    await waitFor(() => expect(document.activeElement?.id).toBe(`ev-${failing[0]}`))
  })

  it('opens the turn a #ev-N link points at', async () => {
    window.history.replaceState(null, '', '#ev-0')
    render(<TranscriptView events={TRANSCRIPT_EVENTS} turnCosts={TRANSCRIPT_TURN_COSTS} />)
    await waitFor(() => expect(document.activeElement?.id).toBe('ev-0'))
  })
})

describe('TranscriptView timeline and payload views', () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = () => undefined
  })

  it('opens a turn from the timeline and jumps from a span to its event', async () => {
    const failing = errorEventKeys(buildTurns(TRANSCRIPT_EVENTS))[0]
    render(<TranscriptView events={TRANSCRIPT_EVENTS} turnCosts={TRANSCRIPT_TURN_COSTS} />)
    const timeline = screen.getByRole('group', { name: 'Turns' })
    expect(within(timeline).getAllByRole('button')).toHaveLength(turnCountOf(TRANSCRIPT_EVENTS))
    fireEvent.click(within(timeline).getByRole('button', { name: 'Turn 1 · 15.0s · 1 error' }))
    const spans = screen.getByRole('group', { name: 'Turn 1 spans' })
    const calls = within(spans).getAllByRole('button', { name: /^Bash/ })
    expect(calls).toHaveLength(3)
    fireEvent.click(calls[1]!)
    await waitFor(() => expect(document.activeElement?.id).toBe(`ev-${failing}`))
  })

  const withResult = (text: string): TranscriptEvent[] => [
    { kind: 'text', role: 'user', uuid: 'p', text: 'Go' },
    { kind: 'tool_use', tool_name: 'Bash', tool_use_id: 'c', input: { command: 'run' } },
    { kind: 'tool_result', tool_name: 'Bash', tool_use_id: 'c', is_error: false, text },
  ]
  const openRun = () => fireEvent.click(screen.getByRole('button', { name: /1 tool call/ }))

  it('shows a JSON result as a tree with nested keys, folding deeper levels', () => {
    render(
      <TranscriptView
        events={withResult('{"meta":{"source":"duckdb"},"rows":[{"region":"EMEA","n":412}]}')}
      />,
    )
    openRun()
    const tree = screen.getByRole('group', { name: 'Bash result' })
    expect(tree).toHaveTextContent('"source": "duckdb"')
    expect(tree).not.toHaveTextContent('"region"')
    fireEvent.click(within(tree).getByRole('button', { name: /\{ 2 keys \}/, expanded: false }))
    expect(tree).toHaveTextContent('"region": "EMEA"')
    fireEvent.click(screen.getAllByRole('button', { name: 'Raw' })[1]!)
    expect(screen.queryByRole('group', { name: 'Bash result' })).toBeNull()
    expect(
      screen.getByText('{"meta":{"source":"duckdb"},"rows":[{"region":"EMEA","n":412}]}'),
    ).toBeInTheDocument()
  })

  it('shows a CSV result, and a CSV field inside JSON, as a table', () => {
    const { unmount } = render(
      <TranscriptView events={withResult('region,orders\nEMEA,412\nAMER,388')} />,
    )
    openRun()
    const table = screen.getByRole('table', { name: 'Bash result' })
    expect(within(table).getByRole('columnheader', { name: 'orders' })).toBeInTheDocument()
    expect(within(table).getAllByRole('row')).toHaveLength(3)
    unmount()
    render(<TranscriptView events={withResult('{"query_name":"q","csv_data":"a,b\\n1,2"}')} />)
    openRun()
    const nested = screen.getByRole('table', { name: 'Bash result csv_data' })
    expect(within(nested).getByRole('columnheader', { name: 'b' })).toBeInTheDocument()
  })
})

describe('locateEvent', () => {
  it('lands a delayed result on its call, even with a card in between', () => {
    const turns = buildTurns([
      { kind: 'text', role: 'user', text: 'Go' },
      { kind: 'tool_use', tool_name: 'Bash', tool_use_id: 'a', input: {} },
      { kind: 'tool_use', tool_name: 'Bash', tool_use_id: 'b', input: {} },
      { kind: 'tool_result', tool_name: 'Bash', tool_use_id: 'b', is_error: false, text: 'b done' },
      { kind: 'tool_result', tool_name: 'Bash', tool_use_id: 'a', is_error: false, text: 'a done' },
    ])
    expect(locateEvent(turns, 4)?.cardKey).toBe(1)
    expect(locateEvent(turns, 3)?.cardKey).toBe(2)
  })
})
