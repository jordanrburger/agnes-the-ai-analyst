import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { ServerConfigApi, SettingsResponse } from '../api'
import { operationsModules } from './operations'
import { ConnectionTestsProvider } from './shared'

/** Renders only this file's cards, so other modules in the same area stay out of the way. */
function AreaConnections({
  api,
  data,
  area,
  client,
}: {
  api: never
  data: SettingsResponse
  area: string
  client: ServerConfigApi
}) {
  return (
    <ConnectionTestsProvider client={client}>
      {operationsModules
        .filter((m) => m.area === area)
        .map((m, i) => (
          <div key={i}>{m.render({ data, client, api })}</div>
        ))}
    </ConnectionTestsProvider>
  )
}

const DATA = { areas: [], settings: [], cards: [] } as unknown as SettingsResponse

const client = {
  connectionTests: vi.fn().mockResolvedValue({ results: {} }),
  recordConnectionTest: vi.fn().mockResolvedValue(undefined),
  save: vi.fn().mockResolvedValue({}),
  overview: vi.fn().mockResolvedValue({ restart: { pending: [] } }),
} as unknown as ServerConfigApi

const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } })
const fail = (status: number, detail: unknown) =>
  Promise.resolve({ error: { detail }, response: { ok: false, status } })

function renderIn(ui: ReactNode) {
  const rootRoute = createRootRoute({ component: () => <>{ui}</> })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const MODELS = {
  provider: 'anthropic',
  default_model: 'm-default',
  current_model: '',
  models: [{ id: 'm-1', label: 'Model one' }],
  source: 'provider',
}
const SUMMARIES = {
  llm_enabled: false,
  locked_by_env: null,
  model: { configured: true, provider: 'anthropic', model: 'm' },
}
const byPath =
  (models: unknown, summaries: unknown = SUMMARIES) =>
  (path: string) =>
    ok(path.includes('summaries') ? summaries : models)

const RESTARTS = {
  requests: [
    {
      id: 1,
      target: 'scheduler',
      lane: null,
      requested_by: 'u1',
      requested_at: new Date().toISOString(),
      acks: [{ process_id: 'p', roles: [], lanes: [], outcome: 'restarting' }],
    },
  ],
  this_process: { process_id: 'p', roles: ['api'], lanes: [], all_in_one: false, supervised: true },
  targets: ['scheduler', 'worker', 'api'],
  worker_lanes: ['heavy'],
  cooldown_seconds: 120,
}

/** Cards start compact unless something needs fixing; this opens one to reach its fields. */
async function open(cardId: string) {
  const toggle = await waitFor(() =>
    within(document.getElementById(cardId) as HTMLElement).getByRole('button', {
      name: /^(Set up|Manage)$/,
    }),
  )
  await userEvent.click(toggle)
}

describe('operations connections', () => {
  it('shows processes, asks before restarting, and posts the request', async () => {
    const POST = vi.fn().mockReturnValue(ok({ request: {}, affects_serving_process: false }))
    const api = { GET: vi.fn().mockReturnValue(ok(RESTARTS)), POST }
    renderIn(<AreaConnections api={api as never} data={DATA} area="server" client={client} />)
    expect(await screen.findByText('Ready')).toBeInTheDocument()
    expect(screen.getByText(/Last restarted just now/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Manage' }))
    await userEvent.click(screen.getByRole('button', { name: 'Restart scheduler' }))
    expect(screen.getByText(/no scheduled job starts/)).toBeInTheDocument()
    expect(POST).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Restart' }))
    expect(POST).toHaveBeenCalledWith('/api/admin/processes/restart', {
      body: { target: 'scheduler', lane: null },
    })
    expect(await screen.findByText(/Restart of the scheduler requested/)).toBeInTheDocument()
  })

  it('shows a calm note on DuckDB', async () => {
    const api = { GET: vi.fn().mockReturnValue(fail(501, 'requires postgres')), POST: vi.fn() }
    renderIn(<AreaConnections api={api as never} data={DATA} area="server" client={client} />)
    expect(await screen.findByText('Not available on this server')).toBeInTheDocument()
    expect(
      screen.getByText(
        'Needs the full server setup (a Postgres database). Ask whoever runs Agnes.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('tests the chosen security check model', async () => {
    const GET = vi.fn().mockImplementation(byPath(MODELS))
    const POST = vi
      .fn()
      .mockReturnValue(ok({ ok: true, model: 'm-default', latency_ms: 120, detail: '' }))
    renderIn(
      <AreaConnections
        api={{ GET, POST } as never}
        data={DATA}
        area="integrations"
        client={client}
      />,
    )
    expect(await screen.findByText('Not tested')).toBeInTheDocument()
    await open('card-cfg-s-artifacts')
    await userEvent.click(screen.getByRole('button', { name: 'Test model' }))
    expect(await screen.findByText(/Works with m-default/)).toBeInTheDocument()
    expect(POST).toHaveBeenCalledWith('/api/admin/artifacts/code-review/test', {
      body: { model: '' },
    })
  })

  it('warns when no AI is set up for the security check', async () => {
    const none = {
      provider: null,
      default_model: null,
      current_model: '',
      models: [],
      source: 'curated',
    }
    const GET = vi.fn().mockImplementation(byPath(none))
    renderIn(
      <AreaConnections
        api={{ GET, POST: vi.fn() } as never}
        data={DATA}
        area="integrations"
        client={client}
      />,
    )
    expect(await screen.findByText('AI not set up')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Test model' })).toBeDisabled()
  })

  it('turns automatic summaries on', async () => {
    const GET = vi.fn().mockImplementation(byPath(MODELS))
    const PUT = vi.fn().mockReturnValue(ok({ ...SUMMARIES, llm_enabled: true }))
    renderIn(
      <AreaConnections
        api={{ GET, PUT, POST: vi.fn() } as never}
        data={DATA}
        area="integrations"
        client={client}
      />,
    )
    expect(await screen.findByText('Off')).toBeInTheDocument()
    await open('card-artifact-summaries-section')
    await userEvent.click(
      screen.getByRole('switch', { name: 'Write missing summaries automatically' }),
    )
    expect(PUT).toHaveBeenCalledWith('/api/admin/artifacts/summaries', {
      body: { llm_enabled: true },
    })
    expect(await screen.findByText('Automatic summaries are on.')).toBeInTheDocument()
  })

  it('locks the summaries switch when the server sets it', async () => {
    const locked = { llm_enabled: true, locked_by_env: 'SOME_VAR', model: { configured: false } }
    const GET = vi.fn().mockImplementation(byPath(MODELS, locked))
    renderIn(
      <AreaConnections
        api={{ GET, PUT: vi.fn() } as never}
        data={DATA}
        area="integrations"
        client={client}
      />,
    )
    expect(await screen.findByText('On, but no AI model')).toBeInTheDocument()
    expect(screen.getByText(/Set on the server \(SOME_VAR\)/)).toBeInTheDocument()
    expect(
      screen.getByRole('switch', { name: 'Write missing summaries automatically' }),
    ).toBeDisabled()
  })
})

describe('unsupervised server', () => {
  it('disables every restart button and says why', async () => {
    const list = { ...RESTARTS, this_process: { ...RESTARTS.this_process, supervised: false } }
    const api = { GET: vi.fn().mockReturnValue(ok(list)), POST: vi.fn() }
    renderIn(<AreaConnections api={api as never} data={DATA} area="server" client={client} />)
    expect(await screen.findByText("Can't restart from here")).toBeInTheDocument()
    expect(screen.getByText(/Restarting isn't possible from here/)).toBeInTheDocument()
    for (const b of screen.getAllByRole('button', { name: /^Restart / })) expect(b).toBeDisabled()
    expect(screen.queryByText(/banner at the top of Overview/)).toBeNull()
  })
})
