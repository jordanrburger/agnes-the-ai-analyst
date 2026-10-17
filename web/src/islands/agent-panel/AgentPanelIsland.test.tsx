import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AgentPanel, AgentPanelApi } from '../../features/agent-panel/api'
import { ApiError } from '../../api/errors'
import { AgentPanelIsland } from './AgentPanelIsland'
import { CLOSE, CONTEXT, OPEN, SHOWN } from './events'

const base: AgentPanel = {
  agent_id: 'a1',
  slug: 'pipeline-digest',
  name: 'Pipeline digest',
  kind: 'built',
  relation: 'owner',
  role: 'Digests the pipeline',
  description: null,
  owner_name: 'Dana Novak',
  can_manage: true,
  builder_path: '/agents?open=a1',
  personal_settings_path: null,
  reach: null,
  channels: [{ id: 'c1', name: 'E2E cloud costs' }],
  other_channel_count: 2,
  tabs: ['about'],
}

function setup(get: AgentPanelApi['get']) {
  const mount = document.createElement('div')
  mount.dataset.placement = 'docked'
  document.body.appendChild(mount)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const shown: unknown[] = []
  document.addEventListener(SHOWN, (e) => shown.push((e as CustomEvent).detail))
  render(
    <QueryClientProvider client={client}>
      <AgentPanelIsland mount={mount} api={{ get }} />
    </QueryClientProvider>,
  )
  return { mount, shown }
}

const open = (agentId = 'a1') =>
  act(() => {
    document.dispatchEvent(new CustomEvent(OPEN, { detail: { agentId } }))
  })

afterEach(() => {
  document.body.innerHTML = ''
})

describe('AgentPanelIsland', () => {
  it('stays closed until asked and says it is ready', () => {
    const { mount } = setup(vi.fn())
    expect(mount.dataset.ready).toBe('1')
    expect(screen.queryByRole('region', { name: 'Agent panel' })).toBeNull()
  })

  it('shows the owner their management link and their own channels', async () => {
    const { shown } = setup(vi.fn().mockResolvedValue(base))
    open()
    expect(await screen.findByText('Digests the pipeline')).toBeTruthy()
    expect(screen.getByText('Open in the agent builder').closest('a')?.getAttribute('href')).toBe(
      '/agents?open=a1',
    )
    expect(screen.getByText('E2E cloud costs')).toBeTruthy()
    expect(screen.getByText('2 other team channels')).toBeTruthy()
    expect(shown).toContainEqual({ agentId: 'a1', docked: true })
  })

  it('gives a recipient the details and nothing to manage', async () => {
    setup(
      vi.fn().mockResolvedValue({
        ...base,
        relation: 'recipient',
        can_manage: false,
        builder_path: null,
        channels: [],
        other_channel_count: 0,
      }),
    )
    open()
    expect(await screen.findByText('Shared by Dana Novak')).toBeTruthy()
    expect(screen.queryByText('Open in the agent builder')).toBeNull()
    expect(screen.queryByText('Team channels')).toBeNull()
  })

  it('says so when the agent is not available to the caller', async () => {
    setup(vi.fn().mockRejectedValue(new ApiError('Agent not found', 404)))
    open()
    expect(await screen.findByText('This agent isn’t available to you.')).toBeTruthy()
  })

  it('closes on request and when the conversation moves to another agent', async () => {
    const { mount } = setup(vi.fn().mockResolvedValue(base))
    open()
    await screen.findByText('Digests the pipeline')
    act(() => {
      document.dispatchEvent(new CustomEvent(CONTEXT, { detail: { agentId: 'a1' } }))
    })
    expect(screen.queryByText('Digests the pipeline')).not.toBeNull()
    act(() => {
      document.dispatchEvent(new CustomEvent(CONTEXT, { detail: { agentId: 'a2' } }))
    })
    expect(screen.queryByText('Digests the pipeline')).toBeNull()
    expect(mount.hidden).toBe(true)
    open()
    await screen.findByText('Digests the pipeline')
    act(() => {
      document.dispatchEvent(new CustomEvent(CLOSE))
    })
    expect(screen.queryByText('Digests the pipeline')).toBeNull()
  })
})
