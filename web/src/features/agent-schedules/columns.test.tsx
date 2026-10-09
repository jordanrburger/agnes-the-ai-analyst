import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { matchesAllTerms } from '../../patterns'
import { SCHEDULE_COLUMNS, scheduleRowActions, searchText } from './columns'
import type { ScheduleRow } from './types'

const BASE: ScheduleRow = {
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
  next_run_at: '2026-10-01T09:00:00Z',
  prompt: 'Summarize overnight activity',
  run_count: 3,
  schedule: '0 9 * * *',
  schedule_label: 'Every day at 9am',
}

const cell = (id: string, row: ScheduleRow) => {
  const col = SCHEDULE_COLUMNS.find((c) => c.id === id)!
  return render(
    <table>
      <tbody>
        <tr>
          <td>{col.cell(row)}</td>
        </tr>
      </tbody>
    </table>,
  )
}

describe('searchText', () => {
  const matches = (term: string) => matchesAllTerms(searchText(BASE), term)
  it('matches name, agent name and prompt', () => {
    expect(matches('morning')).toBe(true)
    expect(matches('ada')).toBe(true)
    expect(matches('overnight')).toBe(true)
    expect(matches('nope')).toBe(false)
  })
  it('matches everything on an empty filter', () => {
    expect(matches('')).toBe(true)
  })
})

describe('schedule column', () => {
  it('links the agent name when a slug exists', () => {
    cell('schedule', BASE)
    expect(screen.getByRole('link', { name: 'Ada' }).getAttribute('href')).toBe(
      '/agents?open=a1&section=schedules',
    )
  })
  it('falls back to plain text without a slug', () => {
    cell('schedule', { ...BASE, agent_slug: null })
    expect(screen.queryByRole('link', { name: 'Ada' })).toBeNull()
    expect(screen.getByText('Ada')).toBeInTheDocument()
  })
})

describe('cadence column', () => {
  it('shows the human label with the raw expression as a tooltip', () => {
    cell('cadence', BASE)
    expect(screen.getByTitle('0 9 * * *')).toHaveTextContent('Every day at 9am')
  })
  it('falls back to the raw expression', () => {
    cell('cadence', { ...BASE, schedule_label: null })
    expect(screen.getByText('0 9 * * *').tagName).toBe('CODE')
  })
})

describe('next run column', () => {
  it('shows a connection issue note beside the next run time', () => {
    cell('next_run', {
      ...BASE,
      connection_issues: [{ id: 'c1', name: 'Slack', kind: 'expired', href: '/x' }],
    })
    expect(screen.getByText('Connection to Slack expired')).toBeInTheDocument()
    expect(document.querySelector('time')).toHaveAttribute('datetime', '2026-10-01T09:00:00Z')
    expect(screen.queryByRole('link', { name: 'Connect' })).toBeNull()
  })
  it('links a never-connected source to its connect page', () => {
    cell('next_run', {
      ...BASE,
      connection_issues: [{ id: 'c1', name: 'Slack', kind: 'not_connected', href: '/me/c/slack' }],
    })
    expect(screen.getByText('Slack not connected')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Connect' })).toHaveAttribute('href', '/me/c/slack')
  })
  it('shows Paused when disabled', () => {
    cell('next_run', { ...BASE, enabled: false, next_run_at: null })
    expect(screen.getByText('Paused')).toBeInTheDocument()
  })
  it('shows Agent is a draft', () => {
    cell('next_run', { ...BASE, agent_is_draft: true, next_run_at: null })
    expect(screen.getByText('Agent is a draft')).toBeInTheDocument()
  })
  it('shows an em dash without a next run', () => {
    cell('next_run', { ...BASE, next_run_at: null })
    expect(screen.getByText('—')).toBeInTheDocument()
  })
})

describe('last run column', () => {
  it("shows Hasn't run yet without any run or dispatch status", () => {
    cell('last_run', BASE)
    expect(screen.getByText("Hasn't run yet")).toBeInTheDocument()
  })
  it('shows the dispatch status when there is no run yet', () => {
    cell('last_run', { ...BASE, last_dispatch_status: 'enqueued' })
    expect(screen.getByText('Queued')).toBeInTheDocument()
  })
  it('shows the run status pill', () => {
    cell('last_run', {
      ...BASE,
      last_run: {
        id: 'r1',
        status: 'failed',
        started_at: '2026-09-30T08:00:00Z',
        asks_owner: false,
        needs_attention: false,
      },
    })
    expect(screen.getByText('failed')).toHaveAttribute('data-tone', 'danger')
  })
})

describe('scheduleRowActions', () => {
  it('enables actions when a slug exists', () => {
    render(<>{scheduleRowActions(BASE, vi.fn(), vi.fn(), vi.fn(), [], true)}</>)
    expect(screen.getByRole('button', { name: 'Run now' })).toBeEnabled()
    expect(screen.getByRole('link', { name: 'Edit' })).toHaveAttribute(
      'href',
      '/agents?open=a1&section=schedules&schedule=s1',
    )
  })
  it('disables mutating actions without a slug', () => {
    render(
      <>{scheduleRowActions({ ...BASE, agent_slug: null }, vi.fn(), vi.fn(), vi.fn(), [], true)}</>,
    )
    expect(screen.getByRole('button', { name: 'Run now' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Pause' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Delete' })).toBeDisabled()
    expect(screen.queryByRole('link', { name: 'Edit' })).toBeNull()
  })
  it('disables the action currently in flight', () => {
    render(<>{scheduleRowActions(BASE, vi.fn(), vi.fn(), vi.fn(), ['run:s1'], true)}</>)
    expect(screen.getByRole('button', { name: 'Run now' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Pause' })).toBeEnabled()
  })
  it('omits Run now when the deployment keeps no run history', () => {
    render(<>{scheduleRowActions(BASE, vi.fn(), vi.fn(), vi.fn(), [], false)}</>)
    expect(screen.queryByRole('button', { name: 'Run now' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Pause' })).toBeEnabled()
  })
})
