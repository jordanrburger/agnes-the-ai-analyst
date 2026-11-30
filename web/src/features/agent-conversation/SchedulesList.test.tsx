import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ScheduleRow } from '../agent-schedules/types'
import { type ScheduleHandlers, SchedulesList } from './SchedulesList'

const SCHEDULE = {
  id: 's1',
  name: 'Daily churn scan',
  schedule: '0 8 * * *',
  schedule_label: 'Every day at 8:00',
  enabled: true,
  next_run_at: null,
  last_run: null,
  run_count: 4,
  connection_issues: [],
} as unknown as ScheduleRow

const failedOnNotion = {
  ...SCHEDULE,
  last_run: {
    id: 'r9',
    status: 'failed',
    started_at: new Date(Date.now() - 3_600_000).toISOString(),
    error_message: 'notion: 401 Unauthorized. No Notion sign-in for this user.',
    error_code: 'mcp_auth_failed',
    acknowledged_at: null,
  },
  connection_issues: [
    { id: 'notion', name: 'Notion', kind: 'not_connected', href: '/me/connections?source=notion' },
  ],
} as unknown as ScheduleRow

const stuck = {
  ...SCHEDULE,
  last_run: {
    id: 'r7',
    status: 'running',
    started_at: new Date(Date.now() - 23 * 3_600_000).toISOString(),
  },
} as unknown as ScheduleRow

const healthy = (s: ScheduleRow) => s.enabled && s.last_run?.status !== 'running'

function mount(schedule: ScheduleRow, extra: Partial<ScheduleHandlers> = {}) {
  const handlers = {
    canRun: healthy,
    runPending: () => false,
    onRun: vi.fn(),
    onStop: vi.fn(),
    ...extra,
  }
  render(<SchedulesList schedules={[schedule]} {...handlers} />)
  return handlers
}

const openMenu = async () => {
  await userEvent.click(screen.getByRole('button', { name: 'Schedule actions' }))
  return (await screen.findAllByRole('menuitem')).map((i) => i.textContent)
}

describe('SchedulesList', () => {
  it('names the cadence and the next run in plain words', () => {
    mount({ ...SCHEDULE, next_run_at: null } as ScheduleRow)
    expect(screen.getByText('Every day at 8:00')).toBeInTheDocument()
    mount({ ...SCHEDULE, id: 's2', enabled: false } as ScheduleRow)
    expect(screen.getByText('Paused')).toBeInTheDocument()
  })

  it('shows a failure as one short line with its fix under the name', () => {
    mount(failedOnNotion, { failures: () => 3 })
    expect(screen.getByText(/^Failed 3 times/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Connect Notion' })).toHaveAttribute(
      'href',
      '/me/connections?source=notion',
    )
    expect(screen.queryByText(/No Notion sign-in/)).toBeNull()
  })

  it('offers the known fix for a budget failure instead of See why', () => {
    const href = '/agents?open=a1&section=execution'
    mount(
      {
        ...SCHEDULE,
        last_run: {
          id: 'r8',
          status: 'failed',
          started_at: new Date(Date.now() - 3_600_000).toISOString(),
          error_code: 'run_budget_exhausted',
          error_message: 'run_budget_exhausted',
          acknowledged_at: null,
          fix: { kind: 'section', label: 'Raise the run budget', href },
        },
      } as unknown as ScheduleRow,
      { onDetails: vi.fn() },
    )
    expect(screen.getByRole('link', { name: 'Raise the run budget' })).toHaveAttribute('href', href)
    expect(screen.queryByRole('button', { name: 'See why' })).toBeNull()
  })

  it('flags a run that waits for a tool approval as Needs you', async () => {
    const waiting = {
      ...SCHEDULE,
      last_run: {
        id: 'r5',
        status: 'needs_attention',
        started_at: new Date(Date.now() - 3_600_000).toISOString(),
        acknowledged_at: null,
      },
    } as unknown as ScheduleRow
    const { onDetails } = mount(waiting, { onDetails: vi.fn() })
    expect(screen.getByText('Needs you')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'See why' }))
    expect(onDetails).toHaveBeenCalledWith('r5')
  })

  it('links the fix of a run that waits for a tool approval', () => {
    const href = '/agents?open=a1&section=tools'
    mount({
      ...SCHEDULE,
      last_run: {
        id: 'r5',
        status: 'needs_attention',
        acknowledged_at: null,
        fix: { kind: 'section', label: 'Allow the tool', href },
      },
    } as unknown as ScheduleRow)
    expect(screen.getByRole('link', { name: 'Allow the tool' })).toHaveAttribute('href', href)
  })

  it('offers Stop on a run that has been going too long', async () => {
    const { onStop } = mount(stuck)
    expect(screen.getByText(/Running too long · 23/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(onStop).toHaveBeenCalledWith('r7')
  })

  it('says who can stop it when stopping is switched off', () => {
    mount(stuck, { onStop: undefined, stopOff: 'Ask an admin to stop it.' })
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
    expect(screen.getByText('Ask an admin to stop it.')).toBeInTheDocument()
  })

  it('keeps Run now in the menu, not beside the row', async () => {
    const { onRun } = mount(SCHEDULE)
    expect(screen.queryByRole('button', { name: 'Run now' })).toBeNull()
    expect(await openMenu()).toEqual(['Run now'])
    await userEvent.click(screen.getByRole('menuitem', { name: 'Run now' }))
    expect(onRun).toHaveBeenCalled()
  })

  it('puts Run now first, then Edit, Pause and Delete', async () => {
    const pause = vi.fn()
    mount(SCHEDULE, {
      menuFor: () => [
        { label: 'Edit…', href: '/agents/build?open=a1&section=schedules&schedule=s1' },
        { label: 'Pause', onSelect: pause },
        { label: 'Delete…', danger: true, onSelect: () => undefined },
      ],
    })
    expect(await openMenu()).toEqual(['Run now', 'Edit…', 'Pause', 'Delete…'])
    await userEvent.click(screen.getByRole('menuitem', { name: 'Pause' }))
    expect(pause).toHaveBeenCalled()
  })

  it('leaves Run now out while it runs', () => {
    mount(stuck)
    expect(screen.queryByRole('button', { name: 'Schedule actions' })).toBeNull()
  })
})
