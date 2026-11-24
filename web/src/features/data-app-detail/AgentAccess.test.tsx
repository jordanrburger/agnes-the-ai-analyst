import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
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
    {
      id: 'a1',
      slug: 'cfo-reporting',
      name: 'CFO reporting',
      description: `Monthly P&L questions ${'x'.repeat(200)}`,
      mine: true,
    },
    { id: 'a2', slug: 'cfo-close', name: 'CFO close', description: '', mine: false },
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

function renderBlock(isAdmin: boolean) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <DataAppDetailTestProviders>
        <AgentAccessBlock api={fakeApi()} slug="cfo-daily-os" isAdmin={isAdmin} />
      </DataAppDetailTestProviders>
    </QueryClientProvider>,
  )
}

describe('AgentAccessBlock', () => {
  it('cuts a long description at 140 characters and expands it from a button', async () => {
    renderBlock(false)
    expect(await screen.findByText('Limit to these agents')).toBeTruthy()
    expect(screen.queryByText('Only some agents')).toBeNull()
    const more = await screen.findByRole('button', { name: 'Show more' })
    expect(more.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByText(/x{200}/)).toBeNull()
    await userEvent.click(more)
    expect(screen.getByRole('button', { name: 'Show less' }).getAttribute('aria-expanded')).toBe(
      'true',
    )
    expect(screen.getByText(/x{200}/)).toBeTruthy()
  })

  it('links to the agent only where the viewer may edit it', async () => {
    renderBlock(false)
    const edit = await screen.findByRole('link', { name: 'Edit agent' })
    expect(edit.getAttribute('href')).toBe('/agents?open=a1')
    expect(screen.queryByRole('link', { name: 'Add description' })).toBeNull()
    expect(screen.getByText('No description yet')).toBeTruthy()
    expect(screen.queryByText('Give each agent a description of what it is good at')).toBeNull()
  })

  it('offers an admin Add description on an agent that is not theirs', async () => {
    renderBlock(true)
    const add = await screen.findByRole('link', { name: 'Add description' })
    expect(add.getAttribute('href')).toBe('/agents?open=a2')
  })

  it('keeps the status beside the buttons as a live region', async () => {
    renderBlock(false)
    const status = (await screen.findByText('Ready. Agents can read this app.')).parentElement!
    expect(status.getAttribute('role')).toBe('status')
    expect(status.getAttribute('aria-live')).toBe('polite')
    expect(status.textContent).toBe('Ready. Agents can read this app.')
    expect(screen.getByRole('button', { name: 'More info' }).parentElement).toBe(
      status.parentElement,
    )
  })
})
