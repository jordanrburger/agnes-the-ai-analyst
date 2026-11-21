import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ToolPart } from '../chat/model'
import type { RunCard, WorkflowRunCardClient } from './api'
import { WorkflowRunCard } from './RunCard'
import { runCardOf } from './runCardResult'

const card = (extra: Partial<RunCard> = {}): RunCard => ({
  offer_id: '1763722000-0123456789abcdef',
  artifact_id: 'wf1',
  title: 'Weekly cloud cost check',
  owner_name: 'Dana',
  yours: false,
  instance: false,
  version: 3,
  activation_id: 'act1',
  summary: 'Compare this week’s cloud spend with the last four weeks',
  fields: null,
  budget_usd: '2',
  live: { allowed: true, reason: null },
  test: { allowed: true, reason: null },
  refusal: null,
  started_live: null,
  started_test: null,
  href: '/workflows/wf1',
  expires_at: '2999-01-01T00:00:00Z',
  expired: false,
  delivery: 'card',
  link: null,
  ...extra,
})

const part = (result: unknown): ToolPart => ({
  type: 'tool',
  tool: 'mcp__agnes__workflow_run_offer',
  tool_use_id: 't1',
  state: 'output-available',
  args: {},
  result: result as ToolPart['result'],
})

function renderCard(initial: RunCard, server: Partial<RunCard> = {}) {
  let current = { ...initial, ...server }
  const run = vi.fn(async () => {
    current = {
      ...current,
      started_live: { id: 'run1', mode: 'live', state: 'running', href: '/workflows/wf1?run=run1' },
    }
  })
  const client = {
    card: async () => current,
    run,
    test: vi.fn(),
  } as unknown as WorkflowRunCardClient
  render(
    <QueryClientProvider client={new QueryClient()}>
      <WorkflowRunCard card={initial} client={client} />
    </QueryClientProvider>,
  )
  return { run }
}

describe('WorkflowRunCard', () => {
  it('reads the card from the offer tool and ignores a refusal', () => {
    expect(runCardOf(part({ status: 'shown', run_card: card() }))?.title).toBe(
      'Weekly cloud cost check',
    )
    expect(runCardOf(part({ status: 'refused', reason: 'workflow_paused' }))).toBeNull()
  })

  it('starts the run on Run and then links it', async () => {
    const { run } = renderCard(card())
    expect(screen.getByText('Version 3 · Dana’s')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Run' }))
    await waitFor(() => expect(run).toHaveBeenCalledTimes(1))
    expect(await screen.findByRole('link', { name: 'Open the run' })).toHaveAttribute(
      'href',
      '/workflows/wf1?run=run1',
    )
    expect(screen.queryByRole('button', { name: 'Run' })).toBeNull()
  })

  it('says Yours on the person’s own workflow', () => {
    renderCard(card({ owner_name: null, yours: true }))
    expect(screen.getByText('Version 3 · Yours')).toBeInTheDocument()
  })

  it('starts nothing when the workflow was activated again before the click', async () => {
    const { run } = renderCard(card(), { activation_id: 'act2', version: 4 })
    fireEvent.click(await screen.findByRole('button', { name: 'Run' }))
    expect(await screen.findByText('Out of date')).toBeInTheDocument()
    expect(run).not.toHaveBeenCalled()
  })

  it('says why a button is off and shows an expired card without buttons', () => {
    renderCard(card({ live: { allowed: false, reason: 'Only its owner starts a live run.' } }))
    expect(screen.getByRole('button', { name: 'Run' })).toHaveAttribute('aria-disabled', 'true')
    renderCard(card({ offer_id: '1-old', expired: true }))
    expect(screen.getByText('Expired')).toBeInTheDocument()
  })
})
