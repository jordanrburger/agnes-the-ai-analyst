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

function fakeApi(access: object = ACCESS): ApiClient {
  const reply = (data: unknown) =>
    Promise.resolve({ data, response: { ok: true, status: 200 } as Response })
  return {
    GET: vi.fn((path: string) => reply(path === '/api/v1/agents' ? OPTIONS : access)),
    PUT: vi.fn(() => reply(access)),
  } as unknown as ApiClient
}

function renderBlock(isAdmin: boolean, api: ApiClient = fakeApi()) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DataAppDetailTestProviders>
        <AgentAccessBlock api={api} slug="cfo-daily-os" isAdmin={isAdmin} />
      </DataAppDetailTestProviders>
    </QueryClientProvider>,
  )
  return api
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

  it('says every agent can read an app without a limit', async () => {
    renderBlock(false, fakeApi({ ...ACCESS, allowed_agents: null }))
    expect(await screen.findByText('Ready. Every agent can read this app.')).toBeTruthy()
  })

  it('counts the agents on the list in the status', async () => {
    renderBlock(false)
    expect(await screen.findByText('Ready. 2 agents from the list can read this app.')).toBeTruthy()
  })

  it('turns on the limit without saving until an agent is picked', async () => {
    const api = renderBlock(false, fakeApi({ ...ACCESS, allowed_agents: null }))
    await userEvent.click(await screen.findByRole('switch', { name: 'Limit to these agents' }))
    expect(screen.getByText(/Pick at least one agent/)).toBeTruthy()
    expect(screen.getByText('Ready. Every agent can read this app.')).toBeTruthy()
    expect(api.PUT).not.toHaveBeenCalled()
  })

  it('warns instead of saying ready when an empty list locks every agent out', async () => {
    renderBlock(false, fakeApi({ ...ACCESS, allowed_agents: [] }))
    expect(await screen.findByText(/No agent can read this app/)).toBeTruthy()
    expect(screen.queryByText(/^Ready/)).toBeNull()
  })

  it('offers the write list apart from the read setting, even with reading off', async () => {
    renderBlock(false, fakeApi({ ...ACCESS, enabled: false, status: 'off', append_agents: [] }))
    expect(await screen.findByText("Agents that may write to this app's tables")).toBeTruthy()
    expect(screen.getByText(/Reading and writing are separate/)).toBeTruthy()
    expect(screen.queryByText('Limit to these agents')).toBeNull()
  })
})
