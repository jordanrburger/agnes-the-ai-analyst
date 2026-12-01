import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { AgentsListApi } from '../agents-list/api'
import { Transcript } from '../agents-list/Transcript'
import { diagramModel } from './diagram'
import { computePasses } from './passes'
import type { RunStep } from './types'

const DEFINITION = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [{ read: { call: 'agnes.query', input: { sql: 'select 1' } } }],
}

const STEP: RunStep = {
  id: 's1',
  run_id: 'r',
  step_path: 'read',
  branch: '',
  iteration: 0,
  state: 'succeeded',
  attempts: 1,
  max_attempts: 1,
  decision: null,
  output: null,
  started_at: '2026-11-29T08:00:00Z',
  finished_at: '2026-11-29T08:01:00Z',
}

describe('the start of a run in Handoffs', () => {
  const model = diagramModel(DEFINITION)
  const start = (trigger_kind: string) =>
    computePasses({ model, definition: DEFINITION, steps: [STEP], run: { trigger_kind } })[0]

  it('says a run started by hand was started by hand, not by the schedule', () => {
    const scheduled = start('schedule')
    const byHand = start('manual')
    expect(byHand?.from.title).toBe('Started by hand')
    expect(byHand?.what).toBe('Started by hand')
    expect(scheduled?.from.title).not.toBe('Started by hand')
  })
})

describe('an agent reply in the full transcript', () => {
  it('shows a one-field JSON reply as its Markdown, not as raw JSON', async () => {
    const reply = JSON.stringify({ findings: '# October drivers\n\nCompute grew.' })
    const client = {
      transcript: async () => ({
        scope: 'full',
        next_cursor: null,
        messages: [{ id: 'm1', role: 'assistant', parts: [{ type: 'text', text: reply }] }],
      }),
    } as unknown as AgentsListApi
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Transcript client={client} slug="a" runId="r" />
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('heading', { name: 'October drivers' })).toBeTruthy()
    expect(screen.queryByText(/findings/)).toBeNull()
  })
})
