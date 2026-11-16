import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { AgentPanel } from './AgentPanel'

const reply: { ownership: Record<string, unknown> } = { ownership: { kind: 'mine' } }

vi.mock('../../api/sessionExpiry', () => ({
  sessionFetch: vi.fn(
    async () =>
      new Response(
        JSON.stringify({
          id: 'ag1',
          name: 'Release Captain',
          role: 'Runs the release train',
          description: 'Cuts the weekly release.',
          status: 'ready',
          mine: reply.ownership.kind === 'mine',
          card: { ownership: reply.ownership },
          accountability: {
            owner: { email: 'greta@x.test', user_id: 'u1', name: 'Greta Ibarra' },
            parent: { id: 'ag0', name: 'Platform Lead Bot' },
            children: [{ id: 'ag2', name: 'Deploy Assistant' }],
            leads_unit: { id: 'unit1', name: 'Release Desk', unit_path: ['Release Desk'] },
            unit_path: ['Platform', 'Release Desk'],
          },
          responsibilities: [{ text: 'Tags the release' }],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
  ),
}))

function mount(isAdmin = false, onPick = vi.fn(), onPickAgent = vi.fn()) {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <AgentPanel id="ag1" isAdmin={isAdmin} onPick={onPick} onPickAgent={onPickAgent} />
    </QueryClientProvider>,
  )
  return { onPick, onPickAgent }
}

describe('the agent panel', () => {
  it('says who answers for the agent, where it sits and offers to open or ask your own agent', async () => {
    reply.ownership = { kind: 'mine' }
    const { onPick, onPickAgent } = mount()
    expect(await screen.findByText('Cuts the weekly release.')).toBeTruthy()
    expect(screen.getByText('Release Desk')).toBeTruthy()
    expect(screen.getByText('Tags the release')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /Greta Ibarra/ }))
    expect(onPick).toHaveBeenCalledWith('greta@x.test')
    fireEvent.click(screen.getByRole('button', { name: /Platform Lead Bot/ }))
    expect(onPickAgent).toHaveBeenCalledWith('ag0')
    fireEvent.click(screen.getByRole('button', { name: /Deploy Assistant/ }))
    expect(onPickAgent).toHaveBeenCalledWith('ag2')
    expect(screen.getByRole('link', { name: 'Open agent' }).getAttribute('href')).toContain('ag1')
    expect(
      screen.getByRole('link', { name: 'Ask Release Captain' }).getAttribute('href'),
    ).toContain('agent=ag1')
  })

  it('offers asking an agent shared with you', async () => {
    reply.ownership = {
      kind: 'shared',
      via_groups: [{ id: 'g1', name: 'Platform' }],
      via_everyone: false,
    }
    mount()
    expect(await screen.findByRole('link', { name: 'Ask Release Captain' })).toBeTruthy()
  })

  it('tells an admin who can use an agent nobody shared with them and links to Admin instead', async () => {
    reply.ownership = { kind: 'shared', via_groups: [], via_everyone: false }
    mount(true)
    expect(
      await screen.findByText(/Only Greta Ibarra and the people it is shared with can ask it/),
    ).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Ask Release Captain' })).toBeNull()
    expect(screen.queryByRole('link', { name: 'Open agent' })).toBeNull()
    expect(screen.getByRole('link', { name: 'Manage in Admin' }).getAttribute('href')).toBe(
      '/admin/agents#agent-ag1',
    )
  })
})
