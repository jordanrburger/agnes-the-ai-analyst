import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { AgentPanel } from './AgentPanel'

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

describe('the agent panel', () => {
  it('says who answers for the agent, where it sits and offers to open or ask it', async () => {
    const onPick = vi.fn()
    const onPickAgent = vi.fn()
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <AgentPanel id="ag1" onPick={onPick} onPickAgent={onPickAgent} />
      </QueryClientProvider>,
    )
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
})
