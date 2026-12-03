import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { homeDashboardApi, type AgentResult } from './api'
import { createApiClient } from '../../api/client'
import { MonitoringHome } from './MonitoringHome'
import { NEEDS_CHAT } from './NoNumbersYet'
import { Tiles } from './Tiles'
import { packed } from './AddTileGallery'

type Client = ReturnType<typeof homeDashboardApi>

beforeEach(() => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query === '(prefers-reduced-motion: reduce)',
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }))
})

afterEach(() => vi.unstubAllGlobals())

const candidates = [
  {
    artifact_id: 'a1',
    artifact_title: 'Finance pulse',
    query_name: 'revenue_mtd',
    description: 'Revenue MTD',
    pinned: true,
  },
  {
    artifact_id: 'a1',
    artifact_title: 'Finance pulse',
    query_name: 'open_receivables',
    description: 'Open receivables',
    pinned: false,
  },
]

function client(pins: object[] = []): Client {
  return {
    features: { artifacts: true, agents: true },
    pins: vi.fn().mockResolvedValue({ pins, limit: 8 }),
    unpin: vi.fn().mockResolvedValue(undefined),
    pin: vi.fn().mockResolvedValue({ id: 'pin-2' }),
    candidates: vi.fn().mockResolvedValue({ candidates, usage: [] }),
    tileData: vi.fn().mockImplementation((_id: string, name: string) =>
      Promise.resolve({
        columns: ['value', 'unit'],
        rows: [[name === 'revenue_mtd' ? 1200 : 87, name === 'revenue_mtd' ? 'EUR' : null]],
        refreshed_at: new Date().toISOString(),
      }),
    ),
    candidateValue: vi.fn().mockImplementation((_id: string, name: string) =>
      Promise.resolve({
        columns: ['value', 'unit'],
        rows: [[name === 'revenue_mtd' ? 1200 : 87, name === 'revenue_mtd' ? 'EUR' : null]],
        refreshed_at: new Date().toISOString(),
      }),
    ),
    pinValue: vi.fn().mockResolvedValue({
      columns: ['value'],
      rows: [[5]],
      refreshed_at: new Date().toISOString(),
    }),
  } as unknown as Client
}

function renderTiles(onTrack = vi.fn(), api: Client = client()) {
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queries}>
      <Tiles client={api} brand="Agnes" onTrack={onTrack} />
    </QueryClientProvider>,
  )
  return onTrack
}

describe('Add a number previews', () => {
  it('reads each preview through Home, not the artifact data route', async () => {
    const api = client()
    renderTiles(vi.fn(), api)
    await userEvent.click(await screen.findByRole('button', { name: /^Add a number/ }))
    await waitFor(() => expect(api.candidateValue).toHaveBeenCalledTimes(2))
    const asked = (api.candidateValue as ReturnType<typeof vi.fn>).mock.calls.map((call) => call[1])
    expect(asked.sort()).toEqual(['open_receivables', 'revenue_mtd'])
    const computed = (api.tileData as ReturnType<typeof vi.fn>).mock.calls.filter(
      (call) => call[2] !== false,
    )
    expect(computed).toEqual([])
  })
})

describe('Add a number', () => {
  it('shows each number’s current value and which ones are already on Home', async () => {
    renderTiles()
    await userEvent.click(await screen.findByRole('button', { name: /^Add a number/ }))
    const dialog = within(await screen.findByRole('dialog'))
    expect(await dialog.findByText('€1,200')).toBeInTheDocument()
    expect(await dialog.findByText('87')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Revenue MTD/, pressed: true })).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /^Open receivables/, pressed: false }),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Finance pulse' })).toBeInTheDocument()
  })

  it('asks Agnes to track what was searched for', async () => {
    renderTiles()
    await userEvent.click(await screen.findByRole('button', { name: /^Add a number/ }))
    await userEvent.type(screen.getByRole('searchbox'), 'churn rate')
    await userEvent.click(
      await screen.findByRole('button', { name: /Ask Agnes to track “churn rate”/ }),
    )
    expect(await screen.findByLabelText('What number do you want to follow?')).toHaveValue(
      'churn rate',
    )
  })

  it('unpins a number that is already on Home from the same list', async () => {
    const api = client([
      {
        id: 'pin-1',
        artifact_id: 'a1',
        query_name: 'revenue_mtd',
        query_description: 'Revenue MTD',
        artifact_title: 'Finance pulse',
        position: 0,
        available: true,
      },
    ])
    renderTiles(vi.fn(), api)
    await userEvent.click(await screen.findByRole('button', { name: /^Add a number/ }))
    await userEvent.click(
      await screen.findByRole('button', { name: /^Revenue MTD/, pressed: true }),
    )
    expect(api.unpin).toHaveBeenCalledWith('pin-1')
  })

  it('opens the picker from the whole Add tile and from the header, with asking Agnes inside', async () => {
    const pinned = [
      {
        id: 'pin-1',
        artifact_id: 'a1',
        query_name: 'revenue_mtd',
        query_description: 'Revenue MTD',
        artifact_title: 'Finance pulse',
        position: 0,
        available: true,
      },
    ]
    renderTiles(vi.fn(), client(pinned))
    await userEvent.click(await screen.findByRole('button', { name: /^Add a number/ }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^Ask Agnes to track a number/ }))
    expect(await screen.findByLabelText('What number do you want to follow?')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Add numbers' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('pins a number from its card and keeps the dialog open to pick more', async () => {
    const api = client()
    renderTiles(vi.fn(), api)
    await userEvent.click(await screen.findByRole('button', { name: /^Add a number/ }))
    await userEvent.click(
      await screen.findByRole('button', { name: /^Open receivables/, pressed: false }),
    )
    expect(api.pin).toHaveBeenCalledWith('a1', 'open_receivables')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /done/i })).toBeInTheDocument()
  })
})

describe('a number that fails in Add a number', () => {
  const failing = (tileData: Client['tileData'], canEdit = true) =>
    ({
      ...client(),
      candidates: vi.fn().mockResolvedValue({
        candidates: [
          {
            artifact_id: 'a2',
            artifact_title: 'Churn report',
            query_name: 'churn_rate',
            description: 'Churn rate',
            data_mode: 'viewer',
            pinned: false,
          },
        ],
        usage: [],
      }),
      tileData,
      candidateValue: tileData,
      artifactAccess: vi.fn().mockResolvedValue({ canEdit, ownerName: 'Dana Novak' }),
    }) as unknown as Client

  const broken = () =>
    vi.fn().mockResolvedValue({ columns: [], rows: [], error: 'Binder Error: column n not found' })

  it('hands a broken query to Agnes when the viewer can edit the artifact', async () => {
    const onTrack = renderTiles(vi.fn(), failing(broken()))
    await userEvent.click(await screen.findByRole('button', { name: 'Add a number' }))
    expect(screen.getByRole('button', { name: /^Churn rate/ })).toBeDisabled()
    await userEvent.click(await screen.findByRole('button', { name: 'Show details' }))
    expect(screen.getByText('Binder Error: column n not found')).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'Fix with Agnes' }))
    await waitFor(() =>
      expect(onTrack).toHaveBeenCalledWith(
        'The live number “churn_rate” in artifact “Churn report” fails with: Binder Error: column n not found. Fix the query so it returns a number.',
      ),
    )
  })

  it('names the owner instead when the viewer cannot edit it', async () => {
    renderTiles(vi.fn(), failing(broken(), false))
    await userEvent.click(await screen.findByRole('button', { name: 'Add a number' }))
    expect(await screen.findByText('Dana Novak, its owner, can fix it.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open artifact' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Fix with Agnes' })).not.toBeInTheDocument()
  })

  it('tries a silent data source again', async () => {
    const tileData = vi
      .fn()
      .mockRejectedValueOnce(new ApiError('Gateway Timeout', 504))
      .mockRejectedValueOnce(new ApiError('Gateway Timeout', 504))
      .mockResolvedValue({ columns: ['value'], rows: [[3]], refreshed_at: null })
    renderTiles(vi.fn(), failing(tileData))
    await userEvent.click(await screen.findByRole('button', { name: 'Add a number' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('button', { name: /^Churn rate/ })).toBeEnabled()
  })
})

describe('Your numbers at the pin limit', () => {
  it('still opens the gallery so a number can be unpinned to make room', async () => {
    const pins = Array.from({ length: 8 }, (_, i) => ({
      id: `pin-${i}`,
      artifact_id: 'a1',
      query_name: i === 0 ? 'revenue_mtd' : `q${i}`,
      query_description: `Number ${i}`,
      artifact_title: 'Finance pulse',
      position: i,
      available: true,
    }))
    renderTiles(vi.fn(), client(pins))
    await userEvent.click(await screen.findByRole('button', { name: /edit numbers/i }))
    expect(await screen.findByRole('button', { name: /^Revenue MTD/, pressed: true })).toBeEnabled()
    expect(screen.getByRole('button', { name: /^Open receivables/, pressed: false })).toBeDisabled()
  })
})

describe('a pinned artifact number', () => {
  it('reads its value through its own pin, not the artifact data route', async () => {
    const pins = ['pin-1', 'pin-2', 'pin-3', 'pin-4'].map((id, i) => ({
      id,
      kind: 'artifact',
      artifact_id: 'a1',
      query_name: `q${i}`,
      query_description: `Number ${i}`,
      artifact_title: 'Finance pulse',
      position: i,
      available: true,
    }))
    const api = client(pins)
    renderTiles(vi.fn(), api)
    await waitFor(() => expect(api.pinValue).toHaveBeenCalledTimes(4))
    expect((api.pinValue as ReturnType<typeof vi.fn>).mock.calls.map((call) => call[0])).toEqual([
      'pin-1',
      'pin-2',
      'pin-3',
      'pin-4',
    ])
    const pinned = new Set(['q0', 'q1', 'q2', 'q3'])
    expect(
      (api.tileData as ReturnType<typeof vi.fn>).mock.calls.filter((call) => pinned.has(call[1])),
    ).toEqual([])
  })
})

describe('a pinned number that fails', () => {
  const pin = {
    id: 'pin-1',
    kind: 'artifact',
    artifact_id: 'a1',
    query_name: 'revenue_mtd',
    query_description: 'Revenue MTD',
    artifact_title: 'Finance pulse',
    position: 0,
    available: true,
  }

  const failingWith = (value: object) => {
    const api = client([pin])
    api.pinValue = vi.fn().mockResolvedValue({ columns: [], rows: [], ...value })
    return api
  }

  const notConnected = {
    mode: 'viewer',
    error: 'credential_missing: connect BigQuery',
    error_connection: { key: 'bigquery', label: 'BigQuery' },
  }

  it('opens the exact connection when the reader’s own account is not connected', async () => {
    renderTiles(vi.fn(), failingWith(notConnected))
    const link = await screen.findByRole('link', { name: 'Connect your account' })
    expect(link.getAttribute('href')).toContain(encodeURIComponent('credential:bigquery'))
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  })

  it('still offers Retry when the data source did not answer', async () => {
    renderTiles(vi.fn(), failingWith({ mode: 'viewer', error: 'Gateway Timeout' }))
    expect(await screen.findByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })
})

describe('the Add numbers gallery layout', () => {
  const group = (id: string, n: number) => ({
    id,
    title: id,
    items: Array.from({ length: n }, (_, i) => ({ artifact_id: id, query_name: `q${i}` })),
  })

  it('keeps every card one column wide and lets small groups share a row', () => {
    const placed = packed(
      [group('revenue', 2), group('pipeline', 2), group('support', 2), group('churn', 1)].map(
        (g) => g as unknown as Parameters<typeof packed>[0][number],
      ),
    )
    expect(placed.map((p) => [p.group.id, p.span])).toEqual([
      ['revenue', 2],
      ['churn', 1],
      ['pipeline', 2],
      ['support', 2],
    ])
  })
})

describe('guided number suggestions', () => {
  const offers = [
    { artifact_id: 'a1', artifact_title: 'Ops', query_name: 'kpi_summary', pinned: false },
    { artifact_id: 'a1', artifact_title: 'Ops', query_name: 'storage_lines', pinned: false },
    { artifact_id: 'a1', artifact_title: 'Ops', query_name: 'open_tickets', pinned: false },
    { artifact_id: 'a1', artifact_title: 'Ops', query_name: 'late_orders', pinned: false },
    { artifact_id: 'a2', artifact_title: 'Sales', query_name: 'mrr', pinned: false },
  ]
  const guided = (canChat: boolean, list = offers) => {
    const api = {
      ...client(),
      features: { artifacts: true, agents: true },
      candidates: vi.fn().mockResolvedValue({ candidates: list, usage: [] }),
      tileData: vi.fn().mockImplementation((_id: string, name: string) =>
        Promise.resolve({
          columns: ['day', 'value'],
          rows:
            name === 'storage_lines'
              ? [
                  ['mon', 1],
                  ['tue', 2],
                ]
              : [['mon', 42]],
          refreshed_at: new Date().toISOString(),
        }),
      ),
    } as unknown as Client
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queries}>
        <Tiles client={api} brand="Agnes" onTrack={canChat ? vi.fn() : undefined} />
      </QueryClientProvider>,
    )
  }

  it('leads with readable numbers and their values, at most two from one artifact', async () => {
    guided(true)
    expect(await screen.findByText('KPI summary')).toBeInTheDocument()
    expect(screen.getByText('MRR')).toBeInTheDocument()
    expect(screen.getByText('Open tickets')).toBeInTheDocument()
    expect(screen.queryByText('Storage lines')).not.toBeInTheDocument()
    expect(screen.queryByText('Late orders')).not.toBeInTheDocument()
    expect(screen.getAllByText('42')).toHaveLength(3)
    expect(screen.queryByText('No numbers pinned yet')).not.toBeInTheDocument()
  })

  it('tells a person without chat why they cannot ask for a new number', async () => {
    guided(false, [])
    await userEvent.click(await screen.findByRole('button', { name: 'Add a number' }))
    expect(await screen.findAllByText(new RegExp(NEEDS_CHAT))).not.toHaveLength(0)
    expect(screen.queryByRole('button', { name: /Ask Agnes to track/ })).not.toBeInTheDocument()
  })
})

describe('guided suggestions past the first batch', () => {
  it('keeps checking until it finds a number behind lists from other artifacts', async () => {
    const lists = Array.from({ length: 9 }, (_, i) => ({
      artifact_id: `l${i}`,
      artifact_title: `List ${i}`,
      query_name: `rows_${i}`,
      pinned: false,
    }))
    const candidates = [
      lists[0],
      { artifact_id: 'l0', artifact_title: 'List 0', query_name: 'late_orders', pinned: false },
      ...lists.slice(1),
    ]
    const api = {
      ...client(),
      features: { artifacts: true, agents: true },
      candidates: vi.fn().mockResolvedValue({ candidates, usage: [] }),
      tileData: vi.fn().mockImplementation((_id: string, name: string) =>
        Promise.resolve({
          columns: ['bucket', 'value'],
          rows:
            name === 'late_orders'
              ? [['all', 9]]
              : [
                  ['a', 1],
                  ['b', 2],
                ],
          refreshed_at: new Date().toISOString(),
        }),
      ),
    } as unknown as Client
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queries}>
        <Tiles client={api} brand="Agnes" onTrack={vi.fn()} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Late orders')).toBeInTheDocument()
  })
})

describe('Monitored numbers on Home', () => {
  it('keeps one source card and stops its automatic tracking when unpinned', async () => {
    const onAsk = vi.fn()
    const mutations: string[] = []
    let pinned = true
    const source = {
      kind: 'artifact',
      artifact_id: 'a1',
      query_name: 'revenue_mtd',
      home_pin_id: 'p1',
    }
    const indicator = { id: 'i1', name: 'Revenue monitor', source }
    const set = {
      id: 's1',
      name: 'Finance',
      scope: 'personal',
      following_set: true,
      indicators: [indicator],
      capabilities: { manage: true, evaluate: true },
      evaluation: {
        id: 'e1',
        status: 'succeeded',
        outdated: false,
        data_stale: false,
        result: {
          evaluated_at: new Date().toISOString(),
          observations: [
            {
              indicator_id: 'i1',
              source,
              status: 'ready',
              value: 1000,
              unit: 'EUR',
              verification: { status: 'unverified' },
            },
          ],
          assessments: [
            {
              indicator_id: 'i1',
              headline: 'Costs increased',
              explanation: 'Recorded assessment',
              evidence: [],
            },
          ],
          evidence: [],
        },
      },
    }
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const request = new Request(input, init)
      const path = new URL(request.url).pathname
      const json = (value: unknown) =>
        new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } })
      if (request.method !== 'GET') {
        mutations.push(`${request.method} ${path}`)
        if (request.method === 'DELETE' && path === '/api/me/home/pins/p1') pinned = false
        else throw new Error(`Unexpected mutation ${path}`)
        return json({ deleted: true })
      }
      if (path === '/api/v1/monitoring/brief')
        return json({
          data: pinned ? [set] : [],
          findings: [],
          selected_count: pinned ? 1 : 0,
          has_more: false,
        })
      if (path === '/api/v1/monitoring/sets/s1') return json(set)
      if (path === '/api/v1/monitoring/selection')
        return json({ set_ids: ['s1'], indicator_ids: [] })
      if (path === '/api/me/home/pins')
        return json({
          pins: pinned
            ? [
                {
                  id: 'p1',
                  ...source,
                  query_description: 'Revenue MTD',
                  available: true,
                  position: 0,
                },
              ]
            : [],
          limit: 8,
        })
      if (path === '/api/me/home/pins/p1/value')
        return json({
          columns: ['value', 'unit'],
          rows: [[1200, 'EUR']],
          refreshed_at: new Date().toISOString(),
        })
      if (path === '/api/me/home/tile-candidates')
        return json({ candidates: [], usage: [], metrics: [] })
      throw new Error(`Unexpected read ${path}`)
    })
    const api = createApiClient('csrf', 'http://localhost')
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queries}>
        <MonitoringHome api={api} enabled onAsk={onAsk} query={{}} onQuery={() => undefined}>
          <Tiles client={homeDashboardApi(api)} onTrack={onAsk} />
        </MonitoringHome>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('€1,200')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Revenue monitor' })).not.toBeInTheDocument()
    expect(mutations).toEqual([])
    expect(screen.queryByText('Needs attention')).not.toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'Costs increased' }))
    await screen.findByRole('dialog', { name: 'Revenue MTD' })
    await userEvent.click(screen.getByRole('button', { name: /^More for / }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Unpin and stop checking' }))
    expect(mutations).toEqual([])
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(mutations).toEqual([])
    await userEvent.click(screen.getByRole('button', { name: /^More for / }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Unpin and stop checking' }))
    await userEvent.click(screen.getByRole('button', { name: /^Unpin$/ }))
    await waitFor(() => expect(screen.queryByText('€1,200')).not.toBeInTheDocument())
    expect(screen.queryByRole('link', { name: 'Revenue monitor' })).not.toBeInTheDocument()
    expect(screen.queryByText('€1,000')).not.toBeInTheDocument()
    expect(mutations).toEqual(['DELETE /api/me/home/pins/p1'])
    expect(onAsk).not.toHaveBeenCalled()
  })
})

describe('Monitoring line on a pinned number', () => {
  const json = (body: unknown) =>
    new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
  const source = { kind: 'artifact', artifact_id: 'a1', query_name: 'churn', home_pin_id: 'p1' }
  const pins = {
    pins: [
      { id: 'p1', ...source, query_description: 'Churned accounts', available: true, position: 0 },
    ],
    limit: 8,
  }
  const set = {
    id: 's1',
    name: 'Home numbers',
    scope: 'personal',
    indicators: [{ id: 'i1', name: 'Churned accounts', source }],
    capabilities: { manage: true, evaluate: true },
    evaluation: {
      id: 'e1',
      status: 'succeeded',
      outdated: false,
      data_stale: false,
      result: {
        evaluated_at: new Date().toISOString(),
        observations: [{ indicator_id: 'i1', source, status: 'ready', value: 4 }],
        assessments: [
          {
            indicator_id: 'i1',
            headline: 'Churn is above its usual range',
            explanation: 'Four accounts left',
            evidence: [],
            status: 'attention',
            severity: 'warning',
            material_change: true,
            material_change_reason: '',
          },
        ],
        evidence: [],
      },
    },
  }
  const finding = (id: string, status: string, acknowledged = false) => ({
    id,
    set_id: 's1',
    indicator_id: 'i1',
    status,
    acknowledged,
    snoozed: false,
    attention_revision: 1,
    evaluation_id: 'e1',
  })
  function serve(briefBody: unknown, opened: string[] = []) {
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(new Request(input, init).url)
      const path = url.pathname
      if (path === '/api/v1/monitoring/brief') return json(briefBody)
      if (path === '/api/me/home/pins') return json(pins)
      if (path === '/api/me/home/pins/p1/value')
        return json({ columns: ['value'], rows: [[4]], refreshed_at: new Date().toISOString() })
      if (path === '/api/me/home/tile-candidates')
        return json({ candidates: [], usage: [], metrics: [] })
      if (path === '/api/v1/monitoring/findings') {
        const id = url.searchParams.get('finding_id') ?? ''
        opened.push(id)
        return json({ data: [finding(id, 'open')] })
      }
      if (path === '/api/v1/monitoring/sets/s1') return json(set)
      if (path === '/api/v1/monitoring/selection')
        return json({ set_ids: ['s1'], indicator_ids: [] })
      if (path === '/api/v1/monitoring/deliveries') return json({})
      throw new Error(`Unexpected ${path}`)
    })
  }
  function show(onQuery: (patch: { finding?: string }) => void = () => undefined, shaped = false) {
    const api = createApiClient('csrf', 'http://localhost')
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queries}>
        <MonitoringHome api={api} enabled query={{}} onQuery={onQuery}>
          <Tiles client={homeDashboardApi(api)} byAttention={shaped} />
        </MonitoringHome>
      </QueryClientProvider>,
    )
  }

  it('marks a number that needs attention and opens its open finding, not a resolved one', async () => {
    serve({
      data: [set],
      findings: [finding('old', 'resolved'), finding('seen', 'open', true), finding('new', 'open')],
      selected_count: 1,
      has_more: false,
    })
    const patches: { finding?: string }[] = []
    show((patch) => patches.push(patch))
    expect(await screen.findByText('Needs attention')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Churn is above its usual range' }))
    expect(patches.at(-1)?.finding).toBe('new')
    expect(screen.queryByText('Monitoring setup pending')).not.toBeInTheDocument()
  })

  it('keeps a seen number flagged while Agnes still judges it off', async () => {
    serve({
      data: [set],
      findings: [finding('seen', 'open', true)],
      selected_count: 1,
      has_more: false,
    })
    show(undefined, true)
    expect(await screen.findByText('Churn is above its usual range')).toBeInTheDocument()
  })

  it('offers Mark as seen until the finding itself says it was seen', async () => {
    const acknowledged = { value: false }
    serve({ data: [set], findings: [], selected_count: 1, has_more: false })
    const fetchFirst = globalThis.fetch
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(new Request(input, init).url)
      if (url.pathname === '/api/v1/monitoring/findings')
        return json({ data: [finding('f9', 'open', acknowledged.value)] })
      return fetchFirst(input, init)
    })
    const api = createApiClient('csrf', 'http://localhost')
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const view = render(
      <QueryClientProvider client={queries}>
        <MonitoringHome api={api} enabled query={{ finding: 'f9' }} onQuery={() => undefined}>
          {null}
        </MonitoringHome>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('button', { name: 'Mark as seen' })).toBeInTheDocument()
    view.unmount()
    acknowledged.value = true
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <MonitoringHome api={api} enabled query={{ finding: 'f9' }} onQuery={() => undefined}>
          {null}
        </MonitoringHome>
      </QueryClientProvider>,
    )
    expect(await screen.findByText(/You marked this as seen/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Mark as seen' })).not.toBeInTheDocument()
  })

  it('says a number is not checked yet only when every monitored set is loaded', async () => {
    serve({ data: [], findings: [], selected_count: 0, has_more: false })
    show()
    await waitFor(() => expect(screen.getByText('Not checked yet')).toBeInTheDocument())
    expect(
      screen.queryByRole('button', { name: /Unpin and stop tracking/ }),
    ).not.toBeInTheDocument()
    cleanup()
    serve({ data: [], findings: [], selected_count: 0, has_more: true, next_cursor: 'c2' })
    show()
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'More monitored sets' })).toBeInTheDocument()
      expect(
        screen.getByRole('button', { name: 'Unpin and stop checking: Churned accounts' }),
      ).toBeInTheDocument()
    })
    expect(screen.queryByText('Not checked yet')).not.toBeInTheDocument()
  })
})

describe('Monitoring review regressions', () => {
  const json = (body: unknown) =>
    new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
  const brief = (data: unknown[] = []) => ({
    data,
    findings: [],
    selected_count: data.length,
    has_more: false,
  })

  it('uses the freshest source snapshot when followed sets share a number', async () => {
    const source = { kind: 'artifact', artifact_id: 'margin-report', query_name: 'gross_margin' }
    const makeSet = (
      id: string,
      value: number | null,
      refreshedAt: string | null,
      evaluatedAt: string,
    ) => ({
      id,
      name: id,
      scope: 'personal',
      capabilities: { evaluate: true },
      indicators: [{ id: `i-${id}`, name: 'Gross margin', source }],
      evaluation: {
        id: `e-${id}`,
        status: 'succeeded',
        outdated: false,
        data_stale: false,
        result: {
          evaluated_at: evaluatedAt,
          observations: [
            {
              indicator_id: `i-${id}`,
              source,
              status: value === null ? 'unavailable' : 'ready',
              value,
              unit: '%',
              refreshed_at: refreshedAt,
            },
          ],
          assessments: [],
          evidence: [],
        },
      },
    })
    const older = makeSet('campaign', 38.4, '2026-11-15T20:42:00Z', '2026-11-15T20:51:00Z')
    const newer = makeSet('costs', 30, '2026-11-15T20:49:00Z', '2026-11-15T20:50:00Z')
    const unavailable = makeSet('partial', null, null, '2026-11-15T20:55:00Z')
    const otherSource = { ...source, query_name: 'bookings' }
    unavailable.indicators.push({ id: 'i-bookings', name: 'Bookings', source: otherSource })
    unavailable.evaluation.result.observations.push({
      indicator_id: 'i-bookings',
      source: otherSource,
      status: 'ready',
      value: 500,
      unit: '%',
      refreshed_at: '2026-11-15T20:55:00Z',
    })
    const opened: string[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(new Request(input, init).url).pathname
      if (path === '/api/v1/monitoring/brief') return json(brief([older, newer, unavailable]))
      if (path === '/api/me/home/pins') return json({ pins: [], limit: 8 })
      if (path === '/api/me/home/tile-candidates')
        return json({ candidates: [], usage: [], metrics: [] })
      if (path === '/api/v1/monitoring/sets/costs') {
        opened.push('costs')
        return json(newer)
      }
      if (path === '/api/v1/monitoring/selection')
        return json({ set_ids: ['campaign', 'costs', 'partial'], indicator_ids: [] })
      throw new Error(`Unexpected ${path}`)
    })
    const api = createApiClient('csrf', 'http://localhost')
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queries}>
        <MonitoringHome api={api} enabled query={{}} onQuery={() => undefined}>
          <Tiles client={homeDashboardApi(api)} />
        </MonitoringHome>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('30%')).toBeInTheDocument()
    expect(screen.queryByText('38.4%')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^costs:/ }))
    await screen.findByRole('dialog', { name: 'Gross margin' })
    expect(opened).toEqual(['costs'])
  })

  it('lists number sets to follow without typing, hides your own Home set and marks followed ones', async () => {
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(new Request(input, init).url)
      const path = url.pathname
      if (path === '/api/v1/monitoring/brief') return json(brief())
      if (path === '/api/me/home/pins')
        return json({
          pins: [
            {
              id: 'p1',
              kind: 'metric',
              artifact_id: '',
              query_name: 'metric1',
              query_description: 'Metric 1',
              available: true,
              position: 0,
            },
          ],
          limit: 8,
        })
      if (path.startsWith('/api/me/home/metrics/'))
        return json({ columns: ['value'], rows: [[42]], refreshed_at: new Date().toISOString() })
      if (path === '/api/me/home/tile-candidates')
        return json({ candidates: [], usage: [], metrics: [] })
      if (path === '/api/v1/monitoring/sets')
        return json({
          data: [
            { id: 'iset_home_abc', name: 'Your numbers', scope: 'personal' },
            { id: 'pulse', name: 'Business pulse', scope: 'shared' },
            { id: 'costs', name: 'Cloud costs', scope: 'shared' },
          ],
          total: 3,
          has_more: false,
        })
      if (path === '/api/v1/monitoring/selection')
        return json({ set_ids: ['iset_home_abc', 'costs'], indicator_ids: [] })
      throw new Error(`Unexpected ${path}`)
    })
    const api = createApiClient('csrf', 'http://localhost')
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queries}>
        <MonitoringHome api={api} enabled query={{}} onQuery={() => undefined}>
          <Tiles client={homeDashboardApi(api)} />
        </MonitoringHome>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('button', { name: 'Add numbers' })).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'Follow number sets' }))
    const dialog = await screen.findByRole('dialog', { name: 'Follow number sets' })
    expect(await within(dialog).findByText('Business pulse')).toBeInTheDocument()
    expect(within(dialog).getByText('Cloud costs')).toBeInTheDocument()
    expect(within(dialog).getByText('Groups · Following')).toBeInTheDocument()
    expect(within(dialog).queryByText('Your numbers')).not.toBeInTheDocument()
    expect(within(dialog).queryByText(/Type at least/)).not.toBeInTheDocument()
  })

  it('keeps the suggested report actionable without an empty-result action', async () => {
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(new Request(input, init).url).pathname
      if (path === '/api/v1/monitoring/brief') return json(brief())
      if (path === '/api/me/home/pins')
        return json({
          pins: [1, 2].map((id) => ({
            id: `p${id}`,
            kind: 'metric',
            artifact_id: '',
            query_name: `metric${id}`,
            query_description: `Metric ${id}`,
            available: true,
            position: id,
          })),
          limit: 8,
        })
      if (path.startsWith('/api/me/home/metrics/'))
        return json({ columns: ['value'], rows: [[42]], refreshed_at: new Date().toISOString() })
      if (path === '/api/me/home/tile-candidates') return json({ candidates: [] })
      throw new Error(`Unexpected ${path}`)
    })
    const api = createApiClient('csrf', 'http://localhost')
    const onQuery = vi.fn()
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const reports = [
      {
        run: { id: 'r1', summary: 'Pipeline is €500.', finished_at: new Date().toISOString() },
        schedule: { id: 'sched1', name: 'Pipeline', agent_id: 'agent1' },
      },
    ] as AgentResult[]
    render(
      <QueryClientProvider client={queries}>
        <MonitoringHome api={api} enabled query={{ numbers: 'Pipeline' }} onQuery={onQuery}>
          <Tiles client={homeDashboardApi(api)} results={reports} />
        </MonitoringHome>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('link', { name: /^Pipeline/ })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Clear search' }))
    await waitFor(() =>
      expect(onQuery).toHaveBeenCalledWith({ numbers: undefined, cursor: undefined }),
    )
  })

  it('finds a same-source indicator alias and opens its matched assessment', async () => {
    const searches: string[] = []
    const opened: string[] = []
    const source = { kind: 'metric', metric_id: 'margin26' }
    const matched = {
      id: 's26',
      name: 'Finance',
      scope: 'shared',
      capabilities: { evaluate: true },
      indicators: [{ id: 'i26', name: 'Region Žluťoučký hřebec26', source }],
    }
    const earlier = {
      ...matched,
      id: 's1',
      name: 'Other context',
      indicators: [{ id: 'i1', name: 'Region Žluťoučký hřebec1', source }],
    }
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(new Request(input, init).url)
      if (url.pathname === '/api/v1/monitoring/brief') {
        searches.push(url.searchParams.get('query') ?? '')
        return json(
          brief(url.searchParams.get('query') === 'zlutoucky hre' ? [earlier, matched] : []),
        )
      }
      if (url.pathname === '/api/me/home/pins')
        return json({
          pins: [
            {
              id: 'pin26',
              ...source,
              artifact_id: '',
              query_name: 'margin26',
              query_description: 'Verify margin',
              available: true,
              position: 0,
            },
          ],
          limit: 8,
        })
      if (url.pathname === '/api/me/home/metrics/margin26')
        return json({ columns: ['value'], rows: [[42]], refreshed_at: new Date().toISOString() })
      if (url.pathname === '/api/me/home/tile-candidates') return json({ candidates: [] })
      if (url.pathname === '/api/v1/monitoring/sets/s26') {
        opened.push('s26')
        return json(matched)
      }
      if (url.pathname === '/api/v1/monitoring/selection')
        return json({ set_ids: ['s1', 's26'], indicator_ids: [] })
      throw new Error(`Unexpected ${url.pathname}`)
    })
    const api = createApiClient('csrf', 'http://localhost')
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queries}>
        <MonitoringHome
          api={api}
          enabled
          query={{ numbers: 'zlutoucky hre' }}
          onQuery={() => undefined}
        >
          <Tiles client={homeDashboardApi(api)} />
        </MonitoringHome>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('button', { name: 'Verify margin' })).toBeInTheDocument()
    expect(screen.getByRole('searchbox')).toHaveValue('zlutoucky hre')
    expect(searches).toContain('zlutoucky hre')
    await userEvent.click(screen.getByRole('button', { name: /Region Žluťoučký hřebec26/ }))
    expect(
      await screen.findByRole('dialog', { name: 'Region Žluťoučký hřebec26' }),
    ).toBeInTheDocument()
    expect(opened).toEqual(['s26'])
  })

  it('refreshes an open finding from queued evaluation to its new saved snapshot', async () => {
    let queued = false
    let completed = false
    let queuedReads = 0
    let requests = 0
    const evaluation = () => ({
      id: completed ? 'e2' : 'e1',
      status: 'succeeded',
      outdated: false,
      data_stale: false,
      result: {
        summary: 'Recorded assessment',
        evaluated_at: new Date().toISOString(),
        observations: [
          {
            indicator_id: 'i1',
            source: { kind: 'metric', metric_id: 'margin' },
            status: 'ready',
            value: completed ? 84 : 42,
          },
        ],
        assessments: [],
        evidence: [],
      },
    })
    const set = () => ({
      id: 's1',
      name: 'Finance',
      scope: 'personal',
      capabilities: { manage: true, evaluate: true },
      current_evaluation_id: evaluation().id,
      evaluation: evaluation(),
      latest_evaluation: queued && !completed ? { id: 'e2', status: 'queued' } : evaluation(),
      indicators: [{ id: 'i1', name: 'Margin', source: { kind: 'metric', metric_id: 'margin' } }],
    })
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const request = new Request(input, init)
      const path = new URL(request.url).pathname
      if (path === '/api/v1/monitoring/brief') return json(brief([set()]))
      if (path === '/api/v1/monitoring/findings')
        return json({
          data: [
            {
              id: 'f1',
              set_id: 's1',
              indicator_id: 'i1',
              evaluation_id: evaluation().id,
              headline: 'Situation',
              explanation: 'Current evidence',
              attention_revision: 1,
            },
          ],
        })
      if (path === '/api/v1/monitoring/sets/s1') {
        if (queued && !completed) queuedReads += 1
        return json(set())
      }
      if (path === '/api/v1/monitoring/selection')
        return json({ set_ids: ['s1'], indicator_ids: [] })
      if (path.startsWith('/api/v1/monitoring/evaluations/')) return json(evaluation())
      if (path === '/api/v1/monitoring/deliveries') return json({ delivered: 1 })
      if (request.method === 'POST' && path === '/api/v1/monitoring/sets/s1/evaluate') {
        queued = true
        requests += 1
        return json({ evaluation_id: 'e2', job_id: 'job2' })
      }
      throw new Error(`Unexpected ${path}`)
    })
    const api = createApiClient('csrf', 'http://localhost')
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queries}>
        <MonitoringHome api={api} enabled query={{ finding: 'f1' }} onQuery={() => undefined}>
          {null}
        </MonitoringHome>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('42')).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Open metric' })).toHaveLength(1)
    await userEvent.click(screen.getByRole('button', { name: /^More for / }))
    expect(screen.queryByRole('menuitem', { name: 'Open metric' })).not.toBeInTheDocument()
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Check now' }))
    await waitFor(() => expect(queuedReads).toBeGreaterThan(0))
    completed = true
    expect(await screen.findByText('84', undefined, { timeout: 5_000 })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /^More for / }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Check now' }))
    await waitFor(() => expect(requests).toBe(2))
  })

  it('addresses Tell someone to the artifact owner and returns focus on Cancel', async () => {
    const source = { kind: 'artifact', artifact_id: 'churn-report', query_name: 'churned_accounts' }
    const explanation = 'Churned accounts rose to 4 in November. '.repeat(10).trim()
    const evaluation = {
      id: 'e1',
      status: 'succeeded',
      outdated: false,
      data_stale: false,
      result: {
        summary: 'One number needs attention',
        evaluated_at: new Date().toISOString(),
        observations: [
          {
            indicator_id: 'i1',
            source,
            status: 'ready',
            value: 4,
            previous: 3,
            period: '2026-11',
            series: [
              { period: '2026-09', value: 3 },
              { period: '2026-10', value: 3 },
              { period: '2026-11', value: 4 },
            ],
          },
        ],
        assessments: [
          {
            indicator_id: 'i1',
            status: 'attention',
            headline: 'Above its usual range: 4 accounts left',
            explanation,
            evidence: [],
          },
        ],
        evidence: [],
      },
    }
    const set = {
      id: 's1',
      name: 'Your numbers',
      scope: 'personal',
      capabilities: { manage: true, evaluate: true },
      current_evaluation_id: 'e1',
      evaluation,
      latest_evaluation: evaluation,
      indicators: [{ id: 'i1', name: 'Churned accounts', source }],
    }
    const finding = {
      id: 'f1',
      set_id: 's1',
      indicator_id: 'i1',
      evaluation_id: 'e1',
      status: 'open',
      headline: 'Above its usual range: 4 accounts left',
      explanation,
      attention_revision: 1,
    }
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const request = new Request(input, init)
      const path = new URL(request.url).pathname
      if (path === '/api/v1/monitoring/brief') return json({ ...brief([set]), findings: [finding] })
      if (path === '/api/v1/monitoring/findings') return json({ data: [finding] })
      if (path === '/api/v1/monitoring/sets/s1') return json(set)
      if (path === '/api/v1/monitoring/selection')
        return json({ set_ids: ['s1'], indicator_ids: [] })
      if (path.startsWith('/api/v1/monitoring/evaluations/')) return json(evaluation)
      if (path === '/api/v1/monitoring/deliveries') return json({ delivered: 1 })
      if (path === '/api/artifacts')
        return json({
          data: [{ id: 'churn-report', owner_name: 'Petra Novak', owner_user_id: 'u2' }],
        })
      throw new Error(`Unexpected ${path}`)
    })
    const api = createApiClient('csrf', 'http://localhost')
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queries}>
        <MonitoringHome
          api={api}
          enabled
          viewerId="u1"
          onAsk={() => undefined}
          query={{ finding: 'f1' }}
          onQuery={() => undefined}
        >
          {null}
        </MonitoringHome>
      </QueryClientProvider>,
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Tell someone' }))
    expect(await screen.findByLabelText('To')).toHaveValue('Petra Novak')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Tell someone' })).toHaveFocus())
  })

  it('reopens a number’s panel from its link', async () => {
    const source = { kind: 'artifact', artifact_id: 'support', query_name: 'tickets_open' }
    const evaluation = {
      id: 'e1',
      status: 'succeeded',
      outdated: false,
      data_stale: false,
      result: {
        summary: 'All calm',
        evaluated_at: new Date().toISOString(),
        observations: [{ indicator_id: 'i1', source, status: 'ready', value: 29, previous: 31 }],
        assessments: [
          {
            indicator_id: 'i1',
            status: 'okay',
            headline: 'Down from last week, within range',
            evidence: [],
          },
        ],
        evidence: [],
      },
    }
    const set = {
      id: 's1',
      name: 'Your numbers',
      scope: 'personal',
      capabilities: { manage: true, evaluate: true },
      current_evaluation_id: 'e1',
      evaluation,
      latest_evaluation: evaluation,
      indicators: [{ id: 'i1', name: 'Support tickets open', source }],
    }
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(new Request(input, init).url).pathname
      if (path === '/api/v1/monitoring/brief') return json(brief([set]))
      if (path === '/api/v1/monitoring/sets/s1') return json(set)
      if (path === '/api/v1/monitoring/selection')
        return json({ set_ids: ['s1'], indicator_ids: [] })
      if (path === '/api/v1/monitoring/deliveries') return json({ delivered: 1 })
      throw new Error(`Unexpected ${path}`)
    })
    const api = createApiClient('csrf', 'http://localhost')
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queries}>
        <MonitoringHome
          api={api}
          enabled
          onAsk={() => undefined}
          query={{ number: 's1.i1' }}
          onQuery={() => undefined}
        >
          {null}
        </MonitoringHome>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('dialog', { name: 'Support tickets open' })).toBeInTheDocument()
  })

  it('lists a whole check’s numbers, worst first, and offers Check now for one never checked', async () => {
    const metric = (id: string) => ({ kind: 'metric', metric_id: id })
    const evaluation = {
      id: 'e1',
      status: 'succeeded',
      outdated: false,
      data_stale: false,
      result: {
        summary: 'One number needs attention.',
        evaluated_at: new Date().toISOString(),
        observations: [
          { indicator_id: 'i1', source: metric('mrr'), status: 'ready', value: 120 },
          { indicator_id: 'i2', source: metric('nrr'), status: 'ready', value: 97 },
        ],
        assessments: [
          { indicator_id: 'i1', status: 'okay', headline: 'Steady', evidence: [] },
          { indicator_id: 'i2', status: 'attention', headline: 'Fell', evidence: [] },
        ],
        evidence: [],
      },
    }
    const set = {
      id: 's1',
      name: 'Business pulse',
      scope: 'shared',
      capabilities: { manage: true, evaluate: true },
      current_evaluation_id: 'e1',
      evaluation,
      latest_evaluation: evaluation,
      indicators: [
        { id: 'i1', name: 'MRR', source: metric('mrr') },
        { id: 'i2', name: 'Net retention', source: metric('nrr') },
        { id: 'i3', name: 'Pipeline coverage', source: metric('pipe') },
      ],
    }
    const patches: Array<Record<string, unknown>> = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(new Request(input, init).url).pathname
      if (path === '/api/v1/monitoring/brief')
        return json({
          ...brief([set]),
          findings: [
            {
              id: 'f2',
              set_id: 's1',
              indicator_id: 'i2',
              evaluation_id: 'e1',
              status: 'open',
              headline: 'Fell',
              acknowledged: false,
              snoozed: false,
              attention_revision: 1,
            },
          ],
        })
      if (path === '/api/v1/monitoring/sets/s1') return json(set)
      if (path === '/api/v1/monitoring/selection')
        return json({ set_ids: ['s1'], indicator_ids: [] })
      if (path === '/api/v1/monitoring/deliveries') return json({ delivered: 1 })
      throw new Error(`Unexpected ${path}`)
    })
    const api = createApiClient('csrf', 'http://localhost')
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const view = render(
      <QueryClientProvider client={queries}>
        <MonitoringHome
          api={api}
          enabled
          query={{ set: 's1' }}
          onQuery={(patch) => patches.push(patch)}
        >
          {null}
        </MonitoringHome>
      </QueryClientProvider>,
    )
    await screen.findByRole('dialog', { name: 'Business pulse' })
    const rows = await screen.findAllByRole('button', {
      name: /MRR|Net retention|Pipeline coverage/,
    })
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringContaining('Net retention'),
      expect.stringContaining('MRR'),
      expect.stringContaining('Pipeline coverage'),
    ])
    await userEvent.click(rows[0]!)
    expect(patches.at(-1)).toMatchObject({ finding: 'f2', set: undefined })
    await userEvent.click(rows[2]!)
    expect(patches.at(-1)).toMatchObject({ set: undefined, number: 's1.i3' })
    view.unmount()
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <MonitoringHome api={api} enabled query={{ number: 's1.i3' }} onQuery={() => undefined}>
          {null}
        </MonitoringHome>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('button', { name: 'Check now' })).toBeEnabled()
    await userEvent.click(screen.getByRole('button', { name: /^More for/ }))
    expect(screen.queryByRole('menuitem', { name: 'Check now' })).not.toBeInTheDocument()
  })
})

describe('Numbers from a followed check', () => {
  const json = (body: unknown) =>
    new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
  const source = (metric: string) => ({ kind: 'metric', metric_id: metric })
  const followedSet = (observations: unknown[], assessments: unknown[] = []) => ({
    id: 'pulse',
    name: 'Business pulse',
    scope: 'shared',
    enabled: true,
    following_set: true,
    capabilities: { evaluate: true },
    indicators: [
      { id: 'i-nrr', name: 'Net retention rate', source: source('revenue/nrr') },
      { id: 'i-pipe', name: 'Pipeline coverage', source: source('sales/pipeline') },
    ],
    evaluation: {
      id: 'e-pulse',
      status: 'succeeded',
      outdated: false,
      data_stale: false,
      result: {
        evaluated_at: '2026-11-20T08:00:00Z',
        observations,
        assessments,
        evidence: [],
      },
    },
  })

  function renderFollowed(set: unknown, findings: unknown[] = []) {
    const evaluations: string[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(new Request(input, init).url).pathname
      if (/^\/api\/v1\/monitoring\/sets\/[^/]+\/evaluate$/.test(path)) {
        evaluations.push(path)
        return json({ id: 'e-again', status: 'queued' })
      }
      if (path === '/api/v1/monitoring/brief')
        return json({
          data: Array.isArray(set) ? set : [set],
          findings,
          selected_count: 1,
          has_more: false,
        })
      if (path === '/api/me/home/pins') return json({ pins: [], limit: 8 })
      if (path === '/api/me/home/tile-candidates')
        return json({ candidates: [], usage: [], metrics: [] })
      throw new Error(`Unexpected ${path}`)
    })
    const api = createApiClient('csrf', 'http://localhost')
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queries}>
        <MonitoringHome api={api} enabled query={{}} onQuery={() => undefined}>
          <Tiles client={homeDashboardApi(api)} byAttention />
        </MonitoringHome>
      </QueryClientProvider>,
    )
    return evaluations
  }

  it('shapes a followed number from its history like a pinned one', async () => {
    renderFollowed(
      followedSet(
        [
          {
            indicator_id: 'i-nrr',
            name: 'Net retention rate',
            source: source('revenue/nrr'),
            status: 'ready',
            value: 106.9,
            unit: '%',
            period: '2026-11-01 00:00:00',
            refreshed_at: new Date().toISOString(),
            series: [
              { period: '2026-06-01 00:00:00', value: 114.2 },
              { period: '2026-07-01 00:00:00', value: 113.8 },
              { period: '2026-08-01 00:00:00', value: 114.6 },
              { period: '2026-09-01 00:00:00', value: 112 },
              { period: '2026-10-01 00:00:00', value: 113 },
              { period: '2026-11-01 00:00:00', value: 106.9 },
            ],
          },
        ],
        [{ indicator_id: 'i-nrr', status: 'attention', headline: 'Fell below its usual range' }],
      ),
      [
        {
          id: 'f-nrr',
          indicator_id: 'i-nrr',
          status: 'open',
          headline: 'Fell below its usual range',
          acknowledged: false,
          snoozed: false,
        },
      ],
    )
    expect(await screen.findByText('106.9%')).toBeInTheDocument()
    expect(screen.getByText('vs Oct')).toBeInTheDocument()
    expect(screen.getByText('Needs attention')).toBeInTheDocument()
    expect(screen.getByText('Fell below its usual range')).toBeInTheDocument()
    expect(screen.getByText(/^Usual range/)).toBeInTheDocument()
    expect(screen.queryByText(/2026-11-01/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Monitoring snapshot/)).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'More for Net retention rate' }))
    expect(
      await screen.findByRole('menuitem', { name: 'Stop following this check' }),
    ).toBeInTheDocument()
  })

  it('keeps a followed number without a value calm and openable', async () => {
    renderFollowed(followedSet([]))
    expect(await screen.findAllByText('Not checked yet')).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Pipeline coverage' })).toBeInTheDocument()
    expect(
      screen.getAllByText('It shows here after the next check of “Business pulse”.'),
    ).toHaveLength(2)
    expect(screen.queryByRole('button', { name: 'Open assessment' })).not.toBeInTheDocument()
    expect(screen.queryByText(/Open the assessment/)).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'More for Pipeline coverage' }))
    expect(
      await screen.findByRole('menuitem', { name: 'Stop following this check' }),
    ).toBeInTheDocument()
  })

  it('checks a followed number again from its card after a failed check', async () => {
    const evaluations = renderFollowed({
      ...followedSet([
        {
          indicator_id: 'i-nrr',
          name: 'Net retention rate',
          source: source('revenue/nrr'),
          status: 'ready',
          value: 106.9,
          unit: '%',
          refreshed_at: new Date().toISOString(),
        },
      ]),
      latest_evaluation: { id: 'e-failed', status: 'failed' },
    })
    expect(await screen.findByText('106.9%')).toBeInTheDocument()
    const again = screen.getAllByRole('button', { name: 'Check again' })
    expect(again).toHaveLength(2)
    await userEvent.click(again[0]!)
    await waitFor(() => expect(evaluations).toHaveLength(1))
  })

  it('checks every failed, running check behind one shared number again', async () => {
    const nrr = (id: string, value: number) => ({
      indicator_id: id,
      name: 'Net retention rate',
      source: source('revenue/nrr'),
      status: 'ready',
      value,
      unit: '%',
      refreshed_at: new Date().toISOString(),
    })
    const failed = (id: string) => ({
      latest_evaluation: { id: 'e-failed', status: 'failed' },
      indicators: [{ id, name: 'Net retention rate', source: source('revenue/nrr') }],
    })
    const pulse = { ...followedSet([nrr('i-pulse', 106.9)]), ...failed('i-pulse') }
    const finance = {
      ...followedSet([nrr('i-finance', 107.1)]),
      ...failed('i-finance'),
      id: 'finance',
      name: 'Finance',
    }
    const paused = {
      ...followedSet([nrr('i-paused', 105)]),
      ...failed('i-paused'),
      id: 'paused',
      name: 'Old pulse',
      enabled: false,
    }
    const evaluations = renderFollowed([pulse, finance, paused])
    await userEvent.click(await screen.findByRole('button', { name: 'Check again' }))
    await waitFor(() =>
      expect([...evaluations].sort()).toEqual([
        '/api/v1/monitoring/sets/finance/evaluate',
        '/api/v1/monitoring/sets/pulse/evaluate',
      ]),
    )
  })

  it('shows the finding of the check that supplies a shared number', async () => {
    const indicator = (id: string) => ({
      indicators: [{ id, name: 'Net retention rate', source: source('revenue/nrr') }],
    })
    const empty = {
      ...followedSet([], [{ indicator_id: 'i-empty', status: 'attention', headline: 'No value' }]),
      ...indicator('i-empty'),
      id: 'empty',
      name: 'Old',
    }
    const pulse = {
      ...followedSet(
        [
          {
            indicator_id: 'i-pulse',
            name: 'Net retention rate',
            source: source('revenue/nrr'),
            status: 'ready',
            value: 106.9,
            unit: '%',
            refreshed_at: new Date().toISOString(),
          },
        ],
        [{ indicator_id: 'i-pulse', status: 'attention', headline: 'Fell below its usual range' }],
      ),
      ...indicator('i-pulse'),
    }
    const open = { status: 'open', acknowledged: false, snoozed: false }
    renderFollowed(
      [empty, pulse],
      [
        { ...open, id: 'f-empty', indicator_id: 'i-empty', headline: 'Dropped last quarter' },
        { ...open, id: 'f-pulse', indicator_id: 'i-pulse', headline: 'Fell below its usual range' },
      ],
    )
    expect(await screen.findByText('106.9%')).toBeInTheDocument()
    expect(screen.getAllByText('Fell below its usual range').length).toBeGreaterThan(0)
    expect(screen.queryByText('Dropped last quarter')).not.toBeInTheDocument()
  })
})
