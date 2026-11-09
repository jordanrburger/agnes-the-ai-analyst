import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { AgentPanel, AgentPanelApi } from '../../features/agent-panel/api'
import { agentSchedulesApi } from '../../features/agent-schedules/api'
import { handoffsApi } from '../../features/agent-handoffs/api'
import { standingApi } from '../../features/personal-agent/standing'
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
  builder_path: '/agents/build?open=a1',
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
      <AgentPanelIsland
        mount={mount}
        api={{
          panel: { get },
          schedules: agentSchedulesApi(createApiClient('', 'http://localhost')),
          standing: standingApi(createApiClient('', 'http://localhost')),
          handoffs: handoffsApi(createApiClient('', 'http://localhost')),
        }}
      />
    </QueryClientProvider>,
  )
  return { mount, shown }
}

const open = (agentId = 'a1') =>
  act(() => {
    document.dispatchEvent(new CustomEvent(OPEN, { detail: { agentId } }))
  })

const OUTDATED = {
  id: 'i1',
  text: 'Answer in Czech',
  revision_id: 'r1',
  source: 'web',
  shared: true,
  shared_outdated: true,
  created_at: '2026-10-01T09:00:00Z',
  updated_at: '2026-10-02T09:00:00Z',
}
let instructionList: unknown

const calls: { method: string; path: string; body: unknown }[] = []
const MORNING = {
  agent_id: 'a1',
  agent_initials: 'PD',
  agent_is_draft: false,
  agent_kind: 'named',
  agent_name: 'Pipeline digest',
  agent_slug: 'pipeline-digest',
  attention_count: 0,
  attention_run_ids: [],
  connection_issues: [],
  enabled: true,
  id: 's1',
  last_dispatch_status: null,
  last_job_id: null,
  last_run: null,
  last_run_at: null,
  name: 'Morning digest',
  next_run_at: null,
  prompt: 'Summarize',
  run_count: 0,
  schedule: 'daily 07:00',
  schedule_label: 'Every day at 07:00 UTC',
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    calls.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null })
    if (req.method === 'GET' && url.pathname === '/api/v1/agent-schedules')
      return json({
        data: [MORNING, { ...MORNING, id: 's9', agent_id: 'other', name: 'Not this agent' }],
        runs_available: true,
        attention_total: 0,
        lapsed_connections: [],
      })
    if (url.pathname.endsWith('/standing-instructions')) return json(instructionList)
    if (url.pathname.includes('/sharing')) return json({ ...OUTDATED, shared_outdated: false })
    if (req.method === 'PATCH') return json({ ...MORNING, enabled: false })
    if (req.method === 'POST') return json({ run_id: null }, 202)
    return json({ detail: 'unhandled' }, 500)
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

const builderLink = () => document.querySelector('a[href="/agents/build?open=a1"]')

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
    await waitFor(() => expect(get).toHaveBeenCalled())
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

  it('lets the owner switch a schedule off and run it now, only for this agent', async () => {
    setup(vi.fn().mockResolvedValue({ ...base, tabs: ['about', 'schedules'] }))
    open()
    await userEvent.click(await screen.findByRole('radio', { name: 'Schedules' }))
    expect(await screen.findByText('Morning digest')).toBeTruthy()
    expect(screen.queryByText('Not this agent')).toBeNull()
    await userEvent.click(screen.getByRole('switch', { name: 'Morning digest is on' }))
    await userEvent.click(screen.getByRole('button', { name: 'Run now' }))
    await waitFor(() => {
      expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual(
        expect.arrayContaining([
          'PATCH /api/v1/agents/pipeline-digest/schedules/s1',
          'POST /api/v1/agents/pipeline-digest/schedules/s1/runs',
        ]),
      )
    })
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ enabled: false })
  })

  it('offers a recipient no Schedules tab', async () => {
    setup(
      vi.fn().mockResolvedValue({
        ...base,
        relation: 'recipient',
        can_manage: false,
        builder_path: null,
        channels: [],
        other_channel_count: 0,
        tabs: ['about'],
      }),
    )
    open()
    await screen.findByText('Shared by Dana Novak')
    expect(screen.queryByRole('radio', { name: 'Schedules' })).toBeNull()
    expect(calls.some((c) => c.path === '/api/v1/agent-schedules')).toBe(false)
  })

  it('lets the owner share an outdated instruction again', async () => {
    instructionList = {
      source: 'server',
      data: [OUTDATED],
      shared_with_you: [],
      limits: { max_count: 20, max_chars: 4000, count: 1, chars: 15 },
      is_agent_owner: true,
    }
    setup(vi.fn().mockResolvedValue({ ...base, tabs: ['about', 'instructions'] }))
    open()
    await userEvent.click(await screen.findByRole('radio', { name: 'Instructions' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Share again' }))
    await waitFor(() =>
      expect(calls.map((c) => `${c.method} ${c.path}`)).toContain(
        'PUT /api/v1/agents/a1/standing-instructions/i1/sharing',
      ),
    )
  })

  it('shows a recipient the shared wording and no sharing control', async () => {
    instructionList = {
      source: 'server',
      data: [{ ...OUTDATED, shared: false, shared_outdated: false }],
      shared_with_you: [{ id: 'o1', text: 'Always cite the source table' }],
      limits: { max_count: 20, max_chars: 4000, count: 1, chars: 15 },
      is_agent_owner: false,
    }
    setup(
      vi.fn().mockResolvedValue({
        ...base,
        relation: 'recipient',
        can_manage: false,
        builder_path: null,
        channels: [],
        other_channel_count: 0,
        tabs: ['about', 'instructions'],
      }),
    )
    open()
    await userEvent.click(await screen.findByRole('radio', { name: 'Instructions' }))
    await screen.findByText('Always cite the source table')
    expect(screen.queryByRole('button', { name: 'Share' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Share again' })).toBeNull()
  })

  it('keeps an unsaved instruction draft when switching tabs', async () => {
    instructionList = {
      source: 'server',
      data: [],
      shared_with_you: [],
      limits: { max_count: 20, max_chars: 4000, count: 0, chars: 0 },
      is_agent_owner: true,
    }
    setup(vi.fn().mockResolvedValue({ ...base, tabs: ['about', 'instructions'] }))
    open()
    await userEvent.click(await screen.findByRole('radio', { name: 'Instructions' }))
    const box = await screen.findByRole('textbox', { name: 'Add an instruction' })
    await userEvent.type(box, 'Answer in Czech')
    await userEvent.click(screen.getByRole('radio', { name: 'About' }))
    await userEvent.click(screen.getByRole('radio', { name: 'Instructions' }))
    expect((await screen.findByRole('textbox', { name: 'Add an instruction' })).textContent).toBe(
      'Answer in Czech',
    )
  })
})
