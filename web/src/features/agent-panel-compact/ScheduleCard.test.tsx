import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import type { ScheduleRow } from '../agent-schedules/types'
import { ScheduleCard } from './ScheduleCard'

const ROUTINE = {
  id: 's1',
  name: 'Morning ARR',
  schedule: 'daily 08:00',
  schedule_label: 'Every day at 08:00',
  enabled: true,
  next_run_at: null,
  last_run: null,
  run_count: 0,
  connection_issues: [],
} as unknown as ScheduleRow

function renderCard(
  client: Partial<AgentSchedulesApi>,
  onChanged = vi.fn(),
  { schedule = ROUTINE, runsAvailable = true } = {},
) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ScheduleCard
        slug="default"
        schedules={[schedule]}
        client={client as AgentSchedulesApi}
        onChanged={onChanged}
        manage
        runsAvailable={runsAvailable}
      />
    </QueryClientProvider>,
  )
  return onChanged
}

describe('ScheduleCard', () => {
  it('adds a schedule in the panel when it may edit there, even before the first one', async () => {
    const api = { GET: () => new Promise(() => {}) } as unknown as ApiClient
    const view = render(
      <QueryClientProvider client={new QueryClient()}>
        <ScheduleCard
          slug="scout"
          schedules={[]}
          client={{} as AgentSchedulesApi}
          onChanged={vi.fn()}
          manage
          runsAvailable
          editHref="/agents/settings?open=a1&section=schedules"
          editor={{ api, agentId: 'a1' }}
        />
      </QueryClientProvider>,
    )
    expect(screen.queryByText('Manage schedules')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Add schedule' }))
    expect(await screen.findByText('Loading schedules…')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add schedule' })).toBeNull()
    view.unmount()
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ScheduleCard
          slug="scout"
          schedules={[ROUTINE]}
          client={{} as AgentSchedulesApi}
          onChanged={vi.fn()}
          manage
          runsAvailable
          editor={{ api, agentId: 'a1' }}
          edit={{ id: 's1', prompt: true }}
        />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Loading schedules…')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add schedule' })).toBeNull()
  })

  it('lets the owner of an agent without a builder run, pause and delete a routine', async () => {
    const runNow = vi.fn().mockResolvedValue({ run_id: 'r1', job_id: 'j1' })
    const remove = vi.fn().mockResolvedValue(undefined)
    const onChanged = renderCard({ runNow, remove, update: vi.fn() })
    expect(screen.queryByText('Manage schedules')).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: 'Schedule actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Pause' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: /edit/i })).toBeNull()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Run now' }))
    expect(runNow).toHaveBeenCalledWith('default', 's1')

    await userEvent.click(screen.getByRole('button', { name: 'Schedule actions' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Delete…' }))
    expect(remove).not.toHaveBeenCalled()
    await userEvent.click(await screen.findByRole('button', { name: 'Delete schedule' }))
    expect(remove).toHaveBeenCalledWith('default', 's1')
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(2))
  })
  it('runs a paused schedule once without resuming it', async () => {
    const runNow = vi.fn().mockResolvedValue({ run_id: 'r2', job_id: 'j2' })
    const update = vi.fn()
    renderCard({ runNow, update }, vi.fn(), { schedule: { ...ROUTINE, enabled: false } })
    await userEvent.click(screen.getByRole('button', { name: 'Schedule actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Resume' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Run now' }))
    expect(runNow).toHaveBeenCalledWith('default', 's1')
    expect(update).not.toHaveBeenCalled()
  })

  it('leaves out Run now where runs are unavailable', async () => {
    renderCard({}, vi.fn(), { runsAvailable: false })
    await userEvent.click(screen.getByRole('button', { name: 'Schedule actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Pause' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Run now' })).toBeNull()
  })

  it('keeps the search and its term visible after deleting the only match drops the list to six', async () => {
    const many = Array.from({ length: 7 }, (_, i) => ({
      ...ROUTINE,
      id: `s${i}`,
      name: i === 0 ? 'Morning ARR' : `Digest ${i}`,
    }))
    const card = (schedules: ScheduleRow[]) => (
      <QueryClientProvider client={new QueryClient()}>
        <ScheduleCard
          slug="default"
          schedules={schedules}
          client={{} as AgentSchedulesApi}
          onChanged={vi.fn()}
          manage
          runsAvailable
        />
      </QueryClientProvider>
    )
    const { rerender } = render(card(many))
    await userEvent.type(screen.getByRole('searchbox', { name: 'Find a schedule' }), 'ARR')
    expect(screen.getByText('Morning ARR')).toBeInTheDocument()
    rerender(card(many.slice(1)))
    expect(screen.getByRole('searchbox', { name: 'Find a schedule' })).toHaveValue('ARR')
    expect(screen.queryByText('Morning ARR')).toBeNull()
    expect(screen.queryAllByText(/^Digest /)).toHaveLength(0)
    await userEvent.click(screen.getAllByRole('button', { name: 'Clear search' }).at(-1)!)
    expect(screen.getAllByText(/^Digest /)).toHaveLength(6)
  })
})
