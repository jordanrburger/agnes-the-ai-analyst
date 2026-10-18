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

const builderLink = () => document.querySelector('a[href="/agents?open=a1"]')

describe('AgentPanelIsland', () => {
  it('shows the owner the builder link and their own channels', async () => {
    const { mount, shown } = setup(vi.fn().mockResolvedValue(base))
    expect(mount.dataset.ready).toBe('1')
    open()
    await screen.findByText('Digests the pipeline')
    expect(builderLink()).not.toBeNull()
    expect(screen.queryByText('E2E cloud costs')).not.toBeNull()
    expect(mount.hidden).toBe(false)
    expect(shown).toContainEqual({ agentId: 'a1', docked: true })
  })

  it('gives a recipient the details with no builder link and no channels', async () => {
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
    await screen.findByText('Digests the pipeline')
    expect(builderLink()).toBeNull()
    expect(screen.queryByText('E2E cloud costs')).toBeNull()
  })

  it('shows nothing of the agent when the server refuses', async () => {
    const get = vi.fn().mockRejectedValue(new ApiError('Agent not found', 404))
    setup(get)
    open()
    await vi.waitFor(() => expect(get).toHaveBeenCalled())
    expect(screen.queryByText('Digests the pipeline')).toBeNull()
    expect(builderLink()).toBeNull()
  })

  it('closes when the conversation moves to another agent or to none', async () => {
    const { mount } = setup(vi.fn().mockResolvedValue(base))
    open()
    await screen.findByText('Digests the pipeline')
    act(() => {
      document.dispatchEvent(new CustomEvent(CONTEXT, { detail: { agentId: 'a1' } }))
    })
    expect(mount.hidden).toBe(false)
    act(() => {
      document.dispatchEvent(new CustomEvent(CONTEXT, { detail: { agentId: 'a2' } }))
    })
    expect(mount.hidden).toBe(true)
    open()
    await screen.findByText('Digests the pipeline')
    act(() => {
      document.dispatchEvent(new CustomEvent(CONTEXT, { detail: { agentId: null } }))
    })
    expect(mount.hidden).toBe(true)
  })

  it('asks the server again every time it opens', async () => {
    const get = vi.fn().mockResolvedValue(base)
    setup(get)
    open()
    await screen.findByText('Digests the pipeline')
    act(() => {
      document.dispatchEvent(new CustomEvent(CLOSE))
    })
    open()
    await screen.findByText('Digests the pipeline')
    expect(get).toHaveBeenCalledTimes(2)
  })
})
