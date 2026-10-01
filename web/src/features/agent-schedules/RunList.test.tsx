import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { RunList } from './RunList'
import type { AgentRun } from './types'

function run(overrides: Partial<AgentRun>): AgentRun {
  return {
    acknowledged_at: null,
    agent_id: 'a1',
    asks_owner: false,
    attention_reason: null,
    cleared_by: null,
    cost_usd: null,
    duration_ms: null,
    error_code: null,
    error_message: null,
    finished_at: null,
    fix: null,
    id: 'r1',
    job_id: null,
    needs_attention: false,
    session_id: null,
    started_at: '2026-10-01T09:00:00Z',
    status: 'succeeded',
    summary: null,
    trigger_kind: 'schedule',
    trigger_ref: 's1',
    usage: null,
    ...overrides,
  } as AgentRun
}

describe('RunList', () => {
  it('explains a failed run with its error message, duration and cost', () => {
    render(
      <RunList
        runs={[
          run({
            status: 'failed',
            error_message: 'Token expired',
            duration_ms: 75000,
            cost_usd: 0.004,
          }),
        ]}
        isAdmin={false}
      />,
    )
    expect(screen.getByText('Token expired')).toBeInTheDocument()
    expect(screen.getByText('1m 15s')).toBeInTheDocument()
    expect(screen.getByText('<$0.01')).toBeInTheDocument()
  })

  it('says a failed run left no message', () => {
    render(<RunList runs={[run({ status: 'failed' })]} isAdmin={false} />)
    expect(screen.getByText('Failed with no message')).toBeInTheDocument()
  })

  it('links a waiting run to its prompt and its conversation', () => {
    render(
      <RunList
        runs={[run({ status: 'needs_input', asks_owner: true, session_id: 'sess1' })]}
        isAdmin={false}
      />,
    )
    expect(screen.getByRole('link', { name: 'Edit the prompt' })).toHaveAttribute(
      'href',
      '/agents?open=a1&section=schedules&schedule=s1&focus=prompt',
    )
    expect(screen.getByRole('link', { name: 'Answer in chat' })).toHaveAttribute(
      'href',
      '/chat?session=sess1',
    )
  })

  it('offers a retry only when one is wired', async () => {
    const onRetry = vi.fn()
    const failed = run({
      status: 'failed',
      asks_owner: true,
      fix: { kind: 'retry', label: 'Try again — the agent stopped responding' } as AgentRun['fix'],
    })
    const { rerender } = render(<RunList runs={[failed]} isAdmin={false} onRetry={onRetry} />)
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(onRetry).toHaveBeenCalledOnce()
    rerender(<RunList runs={[failed]} isAdmin={false} />)
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull()
  })

  it('marks a run a later success cleared and opens its transcript', () => {
    render(
      <RunList
        runs={[run({ cleared_by: 'later_success', session_id: 'sess2' })]}
        isAdmin={false}
      />,
    )
    expect(screen.getByText('Cleared by a later run')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open transcript' })).toHaveAttribute(
      'href',
      '/chat?session=sess2',
    )
  })
})
