import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, renderHook, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { PersonPanel, usePersonAside } from './PersonPanel'

const card = (email: string, name: string, title: string | null = null) => ({
  email,
  user_id: null,
  name,
  in_directory: true,
  unit: 'Data',
  unit_path: ['Data'],
  manager_email: null,
  title,
  source: 'hr',
  updated_at: null,
  status: 'active',
})

let fail = false

vi.mock('../../api/sessionExpiry', () => ({
  sessionFetch: vi.fn(async (path: string) => {
    if (fail) return new Response(JSON.stringify({ detail: 'down' }), { status: 500 })
    if (path.includes('out%40'))
      return new Response(
        JSON.stringify({
          ...card('out@x.test', 'Outsider'),
          in_directory: false,
          manager: null,
          reports: [],
          job_description: null,
          job_description_updated_at: null,
          responsibilities: [],
          agents: [],
          private_agent_count: null,
          helped_count: null,
          backup: null,
          escalation: [],
          also_owns: [],
          ask_agent: null,
          is_self: false,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    if (path.includes('zeno'))
      return new Response(
        JSON.stringify({
          ...card('zeno@x.test', 'Zeno', 'VP'),
          manager: null,
          reports: [card('alex@x.test', 'Alex'), card('pat@x.test', 'Pat Colleague')],
          job_description: null,
          job_description_updated_at: null,
          responsibilities: [],
          agents: [],
          private_agent_count: null,
          helped_count: null,
          backup: null,
          escalation: [],
          also_owns: [],
          ask_agent: null,
          is_self: false,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    const body = {
      ...card('alex@x.test', 'Alex', 'Head of Data'),
      manager: card('zeno@x.test', 'Zeno', 'VP'),
      reports: [1, 2, 3, 4, 5, 6].map((n) => card(`r${n}@x.test`, `Report ${n}`)),
      job_description: null,
      job_description_updated_at: null,
      responsibilities: ['Loads', 'Access', 'Roadmap', 'Hiring'].map((text) => ({
        text,
        note: null,
        cadence: null,
      })),
      agents: [1, 2, 3].map((n) => ({
        id: `ag${n}`,
        name: `Agent ${n}`,
        status: 'ready',
        shared_group_count: 0,
        mine: false,
      })),
      private_agent_count: null,
      helped_count: null,
      backup: null,
      escalation: [],
      also_owns: [],
      ask_agent: null,
      is_self: false,
    }
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }),
}))

function mount(onStartChart = vi.fn(), email = 'alex@x.test') {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <PersonPanel email={email} onPick={() => undefined} onStartChart={onStartChart} />
    </QueryClientProvider>,
  )
  return onStartChart
}

describe('the person panel', () => {
  it('shows the manager, the team counts, three Responsibilities and the actions', async () => {
    fail = false
    const start = mount()
    expect(await screen.findByText('Zeno')).toBeTruthy()
    expect(screen.getByText('6 reports · 3 agents')).toBeTruthy()
    expect(screen.getByText('Loads')).toBeTruthy()
    expect(screen.getByText('Roadmap')).toBeTruthy()
    expect(screen.queryByText('Hiring')).toBeNull()
    expect(screen.getByRole('link', { name: 'Open profile' }).getAttribute('href')).toContain(
      'alex%40x.test',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Start chart here' }))
    expect(start).toHaveBeenCalledWith('alex@x.test')
    expect(await screen.findByText('Pat Colleague')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Report a correction' }))
    expect(await screen.findByRole('dialog', { name: 'Report a correction' })).toBeTruthy()
  })

  it('offers no chart start for someone outside the directory', async () => {
    fail = false
    mount(vi.fn(), 'out@x.test')
    expect(await screen.findByRole('link', { name: 'Open profile' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Start chart here' })).toBeNull()
  })

  it('says it could not load and offers Try again', async () => {
    fail = true
    mount()
    expect(await screen.findByRole('button', { name: 'Try again' })).toBeTruthy()
  })
})

describe('the person aside', () => {
  it('stays in the page closed, so opening it does not remount the chart beside it', () => {
    const { result } = renderHook(
      () =>
        usePersonAside({
          email: undefined,
          onClose: () => undefined,
          onPick: () => undefined,
          onStartChart: () => undefined,
        }),
      {
        wrapper: ({ children }) => (
          <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
        ),
      },
    )
    expect(result.current).toMatchObject({ open: false })
  })
})
