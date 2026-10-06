import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { NeedsYou } from './NeedsYou'
import type { ScheduleRow } from './types'

function row(overrides: Partial<ScheduleRow>): ScheduleRow {
  return {
    agent_id: 'a1',
    agent_initials: 'AA',
    agent_is_draft: false,
    agent_kind: 'default',
    agent_name: 'Ada',
    agent_slug: 'ada',
    attention_count: 0,
    attention_run_ids: [],
    connection_issues: [],
    enabled: true,
    id: 's1',
    last_dispatch_status: null,
    last_job_id: null,
    last_run: null,
    last_run_at: null,
    name: 'Morning digest',
    next_run_at: null,
    prompt: null,
    run_count: 0,
    schedule: '0 9 * * *',
    schedule_label: null,
    ...overrides,
  }
}

function mount(schedules: ScheduleRow[], overrides: Partial<Parameters<typeof NeedsYou>[0]> = {}) {
  return render(
    <NeedsYou
      schedules={schedules}
      isAdmin={false}
      onDismiss={vi.fn()}
      onDismissAll={vi.fn()}
      onRetry={vi.fn()}
      onOpenRuns={vi.fn()}
      {...overrides}
    />,
  )
}

describe('NeedsYou', () => {
  it('renders nothing when no schedule needs attention', () => {
    const { container } = mount([row({})])
    expect(container).toBeEmptyDOMElement()
  })

  it('lists a schedule needing attention with its message', () => {
    mount([
      row({
        attention_count: 1,
        attention_summary: { count: 1, last_message: 'Needs a Slack reconnect', all_failed: true },
      }),
    ])
    expect(screen.getByText('1 schedule needs you')).toBeInTheDocument()
    expect(screen.getByText('Needs a Slack reconnect')).toBeInTheDocument()
  })

  it('shows a conversation fix as two links', () => {
    mount([
      row({
        attention_count: 1,
        attention_summary: {
          count: 1,
          all_failed: false,
          last_status: 'needs_input',
          fix: { kind: 'conversation', label: 'Answer', href: '/chat/1' },
        },
      }),
    ])
    expect(screen.getByRole('link', { name: 'Answer in chat' })).toHaveAttribute('href', '/chat/1')
    expect(screen.getByRole('link', { name: 'Edit the prompt' })).toHaveAttribute(
      'href',
      '/agents?open=a1&section=schedules&schedule=s1&focus=prompt',
    )
  })

  it('shows a retry fix as a button calling onRetry', async () => {
    const onRetry = vi.fn()
    mount(
      [
        row({
          attention_count: 1,
          attention_summary: {
            count: 1,
            all_failed: true,
            fix: { kind: 'retry', label: 'Try again — the agent stopped responding' },
          },
        }),
      ],
      { onRetry },
    )
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(onRetry).toHaveBeenCalled()
  })

  it('offers no retry for a schedule whose agent has no slug', () => {
    mount([
      row({
        agent_slug: null,
        attention_count: 1,
        attention_summary: {
          count: 1,
          all_failed: true,
          fix: { kind: 'retry', label: 'Try again — the agent stopped responding' },
        },
      }),
    ])
    expect(screen.queryByRole('button', { name: /Try again/ })).toBeNull()
    expect(screen.getByRole('button', { name: 'Dismiss' })).toBeInTheDocument()
  })

  it('hides an admin fix link from a non-admin', () => {
    mount([
      row({
        attention_count: 1,
        attention_summary: {
          count: 1,
          all_failed: false,
          fix: { kind: 'admin', label: 'Fix config' },
        },
      }),
    ])
    expect(screen.getByText('Needs an admin')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Fix config' })).toBeNull()
  })

  it('shows an admin fix link to an admin', () => {
    mount(
      [
        row({
          attention_count: 1,
          attention_summary: {
            count: 1,
            all_failed: false,
            fix: { kind: 'admin', label: 'Fix config' },
          },
        }),
      ],
      { isAdmin: true },
    )
    expect(screen.getByRole('link', { name: 'Open server settings' })).toHaveAttribute(
      'href',
      '/admin/server-config#cfg-s-chat',
    )
  })

  it('dismisses one and dismisses all', async () => {
    const onDismiss = vi.fn()
    const onDismissAll = vi.fn()
    mount(
      [
        row({
          id: 's1',
          attention_count: 1,
          attention_summary: { count: 1, all_failed: true },
        }),
      ],
      { onDismiss, onDismissAll },
    )
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(onDismiss).toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss all' }))
    expect(onDismissAll).toHaveBeenCalled()
  })

  it('shows the first five and reveals the rest on demand', async () => {
    const rows = Array.from({ length: 7 }, (_, i) =>
      row({
        id: `s${i}`,
        name: `Schedule ${i}`,
        attention_count: 1,
        attention_summary: { count: 1, all_failed: true },
      }),
    )
    mount(rows)
    expect(screen.getAllByRole('button', { name: /^Schedule \d/ })).toHaveLength(5)
    await userEvent.click(screen.getByRole('button', { name: 'Show 2 more' }))
    expect(screen.getAllByRole('button', { name: /^Schedule \d/ })).toHaveLength(7)
  })
})
