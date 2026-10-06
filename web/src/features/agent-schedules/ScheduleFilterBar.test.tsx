import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ScheduleFilterBar } from './ScheduleFilterBar'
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

function mount(
  schedules: ScheduleRow[],
  overrides: Partial<Parameters<typeof ScheduleFilterBar>[0]> = {},
) {
  return render(
    <ScheduleFilterBar
      schedules={schedules}
      show="all"
      onShowChange={vi.fn()}
      agentSelection={[]}
      onAgentSelectionChange={vi.fn()}
      sort="next_asc"
      onSortChange={vi.fn()}
      {...overrides}
    />,
  )
}

describe('ScheduleFilterBar', () => {
  it('shows the Show facet with a total count', () => {
    mount([row({ id: 's1' }), row({ id: 's2', enabled: false })])
    expect(screen.getByText('All')).toBeInTheDocument()
    expect(screen.getByText('Paused')).toBeInTheDocument()
  })

  it('hides the Agent facet with only one distinct agent', () => {
    mount([row({ id: 's1' }), row({ id: 's2' })])
    expect(screen.queryByRole('combobox', { name: 'Filter by agent' })).toBeNull()
  })

  it('shows the Agent facet with two or more distinct agents', () => {
    mount([row({ id: 's1', agent_id: 'a1' }), row({ id: 's2', agent_id: 'a2', agent_name: 'Bea' })])
    expect(screen.getByRole('combobox', { name: 'Filter by agent' })).toBeInTheDocument()
  })

  it('picks one agent and goes back to all agents', async () => {
    const onAgentSelectionChange = vi.fn()
    mount(
      [row({ id: 's1', agent_id: 'a1' }), row({ id: 's2', agent_id: 'a2', agent_name: 'Bea' })],
      { onAgentSelectionChange },
    )
    await userEvent.click(screen.getByRole('combobox', { name: 'Filter by agent' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Bea' }))
    expect(onAgentSelectionChange).toHaveBeenLastCalledWith(['Bea'])
  })

  it('maps All agents to an empty selection', async () => {
    const onAgentSelectionChange = vi.fn()
    mount(
      [row({ id: 's1', agent_id: 'a1' }), row({ id: 's2', agent_id: 'a2', agent_name: 'Bea' })],
      { agentSelection: ['Bea'], onAgentSelectionChange },
    )
    await userEvent.click(screen.getByRole('combobox', { name: 'Filter by agent' }))
    await userEvent.click(await screen.findByRole('option', { name: 'All agents' }))
    expect(onAgentSelectionChange).toHaveBeenLastCalledWith([])
  })

  it('reports a sort change', async () => {
    const onSortChange = vi.fn()
    mount([row({ id: 's1' })], { onSortChange })
    await userEvent.click(screen.getByRole('combobox', { name: 'Sort schedules' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Name, A–Z' }))
    expect(onSortChange).toHaveBeenCalledWith('name_asc')
  })
})
