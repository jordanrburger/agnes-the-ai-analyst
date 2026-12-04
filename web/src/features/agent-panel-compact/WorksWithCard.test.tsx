import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { AgentReach, AgentsListApi } from '../agents-list/api'
import type { AgentIndexRow } from '../agents-list/model'
import { compactPanelApi } from './api'
import { WorksWithCard } from './WorksWithCard'

const AGENT = {
  id: 'a1',
  name: 'Scout',
  slug: 'scout',
  status: 'ready',
  mine: true,
  editable: true,
  is_default: false,
  ownership: { kind: 'mine', owner_name: null, owner_active: true, via_groups: [] },
  sharing: null,
} as unknown as AgentIndexRow

const reachWith = (items: { id: string; name: string; deleted?: boolean }[]): AgentReach =>
  ({
    agent_id: 'a1',
    owner_name: 'Dana',
    areas: [
      {
        area: 'connections',
        open_ended: false,
        items: items.map((i) => ({ type: 'connection', ...i })),
        hidden_count: 0,
        hidden_label: null,
        hidden: [],
      },
    ],
    acts_as_owner: [],
    acts_as_owner_hidden: 0,
  }) as unknown as AgentReach

function serve(connections: string[]) {
  const puts: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request) => {
      if (input.method === 'PUT') {
        puts.push(await input.json())
        return Response.json({ id: 'a1', connections: [] })
      }
      return Response.json({
        id: 'a1',
        connections,
        plugins_mode: 'selected',
        connections_mode: 'selected',
        tables_mode: 'all',
        memory_mode: 'all',
      })
    }),
  )
  return puts
}

function renderCard(reach: AgentReach) {
  const panelApi = compactPanelApi(createApiClient('csrf', 'http://localhost'))
  const client = { reach: () => Promise.resolve(reach) } as unknown as AgentsListApi
  render(
    <QueryClientProvider client={new QueryClient()}>
      <WorksWithCard
        agent={AGENT}
        client={client}
        onRemoveConnection={(sourceId) => panelApi.removeConnection(AGENT.id, sourceId)}
      />
    </QueryClientProvider>,
  )
}

async function removeFromMenu(name: string) {
  fireEvent.pointerDown(await screen.findByRole('button', { name: `More for ${name}` }), {
    button: 0,
    pointerType: 'mouse',
  })
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Remove…' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Remove' }))
}

afterEach(() => vi.unstubAllGlobals())

describe('WorksWithCard', () => {
  it('removes a connection from the agent after a confirmation', async () => {
    const puts = serve(['src_linear', 'src_slack'])
    renderCard(
      reachWith([
        { id: 'src_linear', name: 'Linear' },
        { id: 'src_slack', name: 'Slack' },
      ]),
    )

    await removeFromMenu('Linear')

    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0]).toEqual({
      connections: ['src_slack'],
      plugins_mode: 'selected',
      tables_mode: 'all',
      memory_mode: 'all',
    })
  })

  it('removes a connection an admin deleted', async () => {
    const puts = serve(['gone-source'])
    renderCard(reachWith([{ id: 'gone-source', name: 'gone-source', deleted: true }]))

    await removeFromMenu('Deleted connection')

    await waitFor(() => expect(puts).toEqual([expect.objectContaining({ connections: [] })]))
  })
})
