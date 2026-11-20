import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { UnitPanel } from './UnitPanel'

const person = (email: string, name: string) => ({ email, name, user_id: null })

const home = {
  unit: 'Treasury',
  unit_path: ['Finance', 'Treasury'],
  sub_units: ['Cash'],
  member_count: 4,
  direct_member_count: 1,
  direct_members: [{ ...person('petra@x.test', 'Petra'), title: 'Treasurer' }],
  lead: { person: person('petra@x.test', 'Petra'), why: 'Reports outside.', candidates: [] },
  agent_count: 1,
  agents: [{ id: 'ag1', name: 'Ledger', role: null, owner: person('petra@x.test', 'Petra') }],
  responsibility_count: 1,
  responsibilities: [{ person: person('petra@x.test', 'Petra'), text: 'Forecasts' }],
  operations: { questions: 12, people_asked: 2, median_answer_seconds: 3600 },
  coverage: [{ reason: 'agent_no_backup', agent: { id: 'ag1', name: 'Ledger' } }],
  owned: [{ kind: 'artifact', id: 'x1', name: 'Cash plan', href: '/artifacts/x1' }],
  owned_hidden_count: 2,
}

vi.mock('../../patterns/listState', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../patterns/listState')>()),
  useUrlSearchTerm: () => ({ term: '', setTerm: vi.fn() }),
}))

vi.mock('../../api/sessionExpiry', () => ({
  sessionFetch: vi.fn(
    async () =>
      new Response(JSON.stringify(home), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
  ),
}))

function mount() {
  const handlers = {
    onPick: vi.fn(),
    onPickAgent: vi.fn(),
    onPickUnit: vi.fn(),
    onFilter: vi.fn(),
  }
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <UnitPanel unit="Finance / Treasury" {...handlers} />
    </QueryClientProvider>,
  )
  return handlers
}

describe('the unit panel', () => {
  it('shows the lead, Responsibilities, operations, gaps, people and agents and what it owns', async () => {
    mount()
    expect((await screen.findAllByText('Petra')).length).toBeGreaterThan(0)
    expect(screen.getByText('Forecasts')).toBeTruthy()
    expect(screen.getByText('12')).toBeTruthy()
    expect(screen.getAllByText('Ledger').length).toBeGreaterThan(0)
    expect(screen.getByText('Cash plan')).toBeTruthy()
  })

  it('opens the panels of the rows and filters by the unit', async () => {
    const handlers = mount()
    fireEvent.click((await screen.findAllByText('Petra'))[0]!)
    expect(handlers.onPick).toHaveBeenCalledWith('petra@x.test')
    fireEvent.click(screen.getAllByText('Ledger')[0]!)
    expect(handlers.onPickAgent).toHaveBeenCalledWith('ag1')
    fireEvent.click(screen.getByText('Cash'))
    expect(handlers.onPickUnit).toHaveBeenCalledWith('Finance / Treasury / Cash')
    fireEvent.click(screen.getAllByRole('button').at(-1)!)
    expect(handlers.onFilter).toHaveBeenCalledWith('Finance / Treasury')
  })
})
