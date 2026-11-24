import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import { AgentAccessBlock } from './AgentAccess'
import { DataAppDetailTestProviders } from './testProviders'

const ACCESS = {
  enabled: true,
  allowed_agents: [
    { id: 'a1', slug: 'cfo-reporting', name: 'CFO reporting' },
    { id: 'a2', slug: 'cfo-close', name: 'CFO close' },
  ],
  status: 'ready',
  problems: [],
  synced_at: null,
  about: null,
  metrics: [],
  charts: [],
  views: [],
  tabs: [],
}

const OPTIONS = {
  data: [
    { id: 'a1', slug: 'cfo-reporting', name: 'CFO reporting', description: 'Monthly P&L questions' },
    { id: 'a2', slug: 'cfo-close', name: 'CFO close', description: '' },
  ],
}

function fakeApi(): ApiClient {
  const reply = (data: unknown) =>
    Promise.resolve({ data, response: { ok: true, status: 200 } as Response })
  return {
    GET: vi.fn((path: string) => reply(path === '/api/v1/agents' ? OPTIONS : ACCESS)),
    PUT: vi.fn(() => reply(ACCESS)),
  } as unknown as ApiClient
}

describe('AgentAccessBlock', () => {
  it('lists the chosen agents with their descriptions and hints at the missing one', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DataAppDetailTestProviders>
          <AgentAccessBlock api={fakeApi()} slug="cfo-daily-os" />
        </DataAppDetailTestProviders>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Limit to these agents')).toBeTruthy()
    expect(await screen.findByText('Monthly P&L questions')).toBeTruthy()
    expect(
      await screen.findByText('Give each agent a description of what it is good at'),
    ).toBeTruthy()
    expect(screen.queryByText('Only some agents')).toBeNull()
    const status = await screen.findByRole('status')
    expect(status.getAttribute('aria-live')).toBe('polite')
    expect(status.textContent).toBe('Ready. Agents can read this app.')
    const buttons = screen.getByRole('button', { name: 'More info' })
    expect(buttons.parentElement).toBe(status.parentElement)
  })
})
