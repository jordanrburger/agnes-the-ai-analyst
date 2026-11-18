import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, renderHook, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { PersonPanel, usePeopleAside } from './PersonPanel'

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
    if (path.includes('pat%40'))
      return new Response(
        JSON.stringify({
          ...card('pat@x.test', 'Pat Colleague', 'Analyst'),
          manager: card('zeno@x.test', 'Zeno', 'VP'),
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
          ask_agent: { id: 'ag9', name: 'Pat Helper' },
          is_self: false,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    if (path.includes('grp%40') || path.includes('nogrp%40'))
      return new Response(
        JSON.stringify({
          ...card('grp@x.test', 'Gia Grouped'),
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
          capabilities: [
            {
              id: 'cap1',
              name: 'Dashboards',
              description: null,
              state: 'confirmed',
              holder: { kind: 'person', person: null, agent: null, accountable: {} },
              topic: null,
              confirmations: 2,
              kinds: [],
              last_evidence_at: null,
              holder_agreed_at: null,
              mine: false,
            },
          ],
          ...(path.includes('nogrp%40')
            ? {}
            : {
                groups: [
                  { id: 'g1', label: 'Data team', origin: 'okta', unlisted: false },
                  { id: 'g2', label: 'Finance', origin: 'google', unlisted: true },
                ],
              }),
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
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

function mount(onStartChart = vi.fn(), email = 'alex@x.test', onPickAgent = vi.fn()) {
  const unitHref = (path: readonly string[]) => `/people?view=chart&unit=${path.join('/')}`
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <PersonPanel
        email={email}
        onPick={() => undefined}
        onPickAgent={onPickAgent}
        onStartChart={onStartChart}
        unitHref={unitHref}
      />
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
    expect(screen.getByText('alex@x.test')).toBeTruthy()
    expect(screen.getByText('Loads')).toBeTruthy()
    expect(screen.getByText('Roadmap')).toBeTruthy()
    expect(screen.queryByText('Hiring')).toBeNull()
    expect(screen.getByText('What colleagues can come to Alex for')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Show 1 more Responsibility' }))
    expect(screen.getByText('Hiring')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Open profile' }).getAttribute('href')).toContain(
      'alex%40x.test',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Start chart here' }))
    expect(start).toHaveBeenCalledWith('alex@x.test')
    expect(await screen.findByText('Pat Colleague')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Report a correction' }))
    expect(await screen.findByRole('dialog', { name: 'Report a correction' })).toBeTruthy()
  })

  it('shows the details of someone with nobody under them instead of an empty team', async () => {
    fail = false
    mount(vi.fn(), 'pat@x.test')
    expect(await screen.findByText('pat@x.test')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Data' }).getAttribute('href')).toBe(
      '/people?view=chart&unit=Data',
    )
    expect(screen.queryByText(/0 reports/)).toBeNull()
    expect(
      screen.getByText('Pat has not written down what colleagues can come to them for yet.'),
    ).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Ask Pat Helper' }).getAttribute('href')).toContain(
      'agent=ag9',
    )
  })

  it('opens an agent of theirs in the panel and offers no Ask for agents not shared with you', async () => {
    fail = false
    const pick = vi.fn()
    mount(vi.fn(), 'alex@x.test', pick)
    fireEvent.click(await screen.findByRole('button', { name: /Agent 2/ }))
    expect(pick).toHaveBeenCalledWith('ag2')
    expect(screen.queryByRole('link', { name: /^Ask / })).toBeNull()
  })

  it('offers no chart start for someone outside the directory', async () => {
    fail = false
    mount(vi.fn(), 'out@x.test')
    expect(await screen.findByRole('link', { name: 'Open profile' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Start chart here' })).toBeNull()
  })

  it('lists the groups after Capabilities', async () => {
    fail = false
    mount(vi.fn(), 'grp@x.test')
    const heading = await screen.findByText('Groups')
    const capabilities = screen.getByText('Capabilities')
    expect(
      capabilities.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Data team' }).getAttribute('href')).toBe(
      '/people/groups/g1',
    )
    expect(screen.getByRole('link', { name: 'Finance' })).toBeTruthy()
  })

  it('shows no Groups heading for a person without groups', async () => {
    fail = false
    mount(vi.fn(), 'nogrp@x.test')
    expect(await screen.findByText('Capabilities')).toBeTruthy()
    expect(screen.queryByText('Groups')).toBeNull()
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
        usePeopleAside({
          email: undefined,
          isAdmin: false,
          onClose: () => undefined,
          onPick: () => undefined,
          onPickAgent: () => undefined,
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
