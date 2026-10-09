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
import type {
  ChatReadiness,
  DatasourceSecrets,
  OverviewResponse,
  ServerConfigApi,
  SettingsResponse,
} from '../api'
import { settingAnchor } from '../../../patterns/settingsParts'
import { AreaConnections } from '.'

function settings(type: string, stackUrl = ''): SettingsResponse {
  const s = (key: string, value: unknown) =>
    ({ key, value }) as unknown as SettingsResponse['settings'][number]
  return {
    areas: [],
    settings: [s('data_source.type', type), s('data_source.keboola.stack_url', stackUrl)],
    cards: [
      {
        card_id: 'cfg-s-data_source',
        title: 'Data source',
        area: 'data',
        group: 'Keboola',
        items: [],
        href: '#',
      },
      {
        card_id: 'chat-section',
        title: 'Cloud chat',
        area: 'chat',
        group: 'Chat',
        items: [],
        href: '#',
      },
      {
        card_id: 'some-classic-section',
        title: 'Something still classic',
        area: 'chat',
        group: 'Other',
        items: [],
        href: '/slack',
      },
    ],
  }
}

function readiness(
  over: Partial<ChatReadiness> = {},
  key = { set: false, required: true },
): ChatReadiness {
  return {
    enabled: true,
    anthropic_api_key_source: key.set ? 'page' : 'unset',
    anthropic_api_key_server_fallback: false,
    provider: 'kai-agent',
    llm_provider: 'anthropic',
    secrets: { anthropic_api_key: key },
    missing: key.required && !key.set ? ['anthropic_api_key'] : [],
    ready: false,
    unmetered_caps: [],
    llm_runtime: null,
    ...over,
  }
}

const OVERVIEW = {
  attention: [],
  signin_methods: [],
  areas: {},
  setup: [],
  restart: { can_restart: false, reason: null, last_started_at: '', pending: [] },
} as unknown as OverviewResponse

const NO_SECRETS: DatasourceSecrets = {
  can_store_secrets: true,
  secrets: [
    { name: 'KEBOOLA_STORAGE_TOKEN', source: 'unset', has_value: false },
    { name: 'BIGQUERY_SERVICE_ACCOUNT_JSON', source: 'unset', has_value: false },
  ],
}

function client(over: Partial<ServerConfigApi> = {}): ServerConfigApi {
  return {
    chatReadiness: vi.fn().mockResolvedValue(readiness()),
    overview: vi.fn().mockResolvedValue(OVERVIEW),
    datasourceSecrets: vi.fn().mockResolvedValue(NO_SECRETS),
    sourceConnections: vi.fn().mockResolvedValue([]),
    connectionTests: vi.fn().mockResolvedValue({ results: {} }),
    recordConnectionTest: vi.fn().mockResolvedValue(undefined),
    testKeboola: vi.fn(),
    testBigQuery: vi.fn(),
    testChatKey: vi.fn(),
    ...over,
  } as unknown as ServerConfigApi
}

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

function aiSettings(over: Record<string, unknown> = {}): SettingsResponse {
  const base = settings('keboola')
  return {
    ...base,
    settings: [
      ...base.settings,
      { key: 'ai.provider', value: 'anthropic' } as unknown as SettingsResponse['settings'][number],
      {
        key: 'ai.api_key',
        value: null,
        secret_set: true,
        source: 'changed',
        locked: false,
        ...over,
      } as unknown as SettingsResponse['settings'][number],
    ],
  }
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

describe('AreaConnections', () => {
  it('never calls a saved AI key working until a test passes', async () => {
    const testAiKey = vi.fn().mockResolvedValue({
      ok: false,
      text: 'The provider rejected the credentials in the AI settings.',
    })
    renderIn(
      <AreaConnections
        api={{} as never}
        data={aiSettings()}
        area="ai"
        client={client({ testAiKey })}
      />,
    )
    expect(await screen.findByText('Key saved, not tested')).toBeInTheDocument()
    await open(settingAnchor('ai.api_key'))
    await userEvent.click(screen.getByRole('button', { name: 'Test the key' }))
    expect(await screen.findByText(/rejected the credentials/)).toBeInTheDocument()
    expect(screen.getByText('Test failed')).toBeInTheDocument()
  })

  it('asks for an AI key when none is saved', async () => {
    renderIn(
      <AreaConnections
        api={{} as never}
        data={aiSettings({ secret_set: false })}
        area="ai"
        client={client()}
      />,
    )
    expect(await screen.findByText('Not set up')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Test the key' })).toBeDisabled()
  })

  it('stores a new AI key as a secret and saves only its reference in the settings', async () => {
    const setAiKey = vi.fn().mockResolvedValue('${LLM_API_KEY}')
    const save = vi.fn().mockResolvedValue({})
    renderIn(
      <AreaConnections
        api={{} as never}
        data={aiSettings({ secret_set: false })}
        area="ai"
        client={client({
          setAiKey,
          save,
          testAiKey: vi.fn().mockResolvedValue({ ok: true, text: 'ok' }),
        })}
      />,
    )
    const card = await screen.findByText('Not set up')
    const box = card.closest('.connection') as HTMLElement
    await userEvent.type(within(box).getByPlaceholderText('sk-ant-…'), 'sk-ant-new')
    await userEvent.click(within(box).getByRole('button', { name: /Save key/ }))
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith({ ai: { api_key: '${LLM_API_KEY}' } }, []),
    )
    expect(setAiKey).toHaveBeenCalledWith('sk-ant-new')
  })

  it('says chat cannot answer when it is on without a key, and keeps other classic links', async () => {
    renderIn(
      <AreaConnections
        api={{} as never}
        data={settings('keboola')}
        area="chat"
        client={client()}
      />,
    )
    expect(await screen.findByText("Missing, chat can't answer")).toBeInTheDocument()
    expect(screen.getByText('Still on the classic settings page for now')).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: /Open classic settings/ })
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute('href', '/slack')
  })

  it('needs no key when chat signs in another way, and can still test', async () => {
    const c = client({
      chatReadiness: vi.fn().mockResolvedValue(readiness({}, { set: false, required: false })),
    })
    renderIn(
      <AreaConnections api={{} as never} data={settings('keboola')} area="chat" client={c} />,
    )
    expect(await screen.findByText('No key needed')).toBeInTheDocument()
    expect(screen.queryByLabelText('Anthropic key for chat')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Manage' }))
    expect(screen.getByRole('button', { name: 'Test chat' })).toBeEnabled()
  })

  it('names other things chat is missing', async () => {
    const c = client({
      chatReadiness: vi
        .fn()
        .mockResolvedValue(
          readiness({ missing: ['kai_host_jwt_secret'] }, { set: true, required: true }),
        ),
    })
    renderIn(
      <AreaConnections api={{} as never} data={settings('keboola')} area="chat" client={c} />,
    )
    expect(await screen.findByText('Chat is missing something')).toBeInTheDocument()
    expect(screen.getByText(/the chat engine secret on the server/)).toBeInTheDocument()
  })

  it('says a new chat key waits for a restart', async () => {
    const c = client({
      chatReadiness: vi
        .fn()
        .mockResolvedValue(readiness({ enabled: false }, { set: true, required: false })),
      overview: vi.fn().mockResolvedValue({
        ...OVERVIEW,
        restart: {
          ...OVERVIEW.restart,
          pending: [
            {
              key: 'card:chat-section',
              label: 'Chat key',
              area: 'chat',
              saved_at: '',
              saved_by: '',
              targets: [],
            },
          ],
        },
      }),
    })
    renderIn(
      <AreaConnections api={{} as never} data={settings('keboola')} area="chat" client={c} />,
    )
    expect(await screen.findByText('Saved, applies after restart')).toBeInTheDocument()
  })

  it('shows both sources, the main one first, with what it still needs', async () => {
    renderIn(
      <AreaConnections
        api={{} as never}
        data={settings('keboola')}
        area="data"
        client={client()}
      />,
    )
    expect(await screen.findByText('Keboola (main data source)')).toBeInTheDocument()
    expect(screen.getByText('BigQuery')).toBeInTheDocument()
    expect(screen.getByText('Keboola address missing')).toBeInTheDocument()
    const keboola = document.getElementById('card-source-keboola') as HTMLElement
    expect(within(keboola).getByRole('button', { name: 'Test connection' })).toBeDisabled()
    expect(within(keboola).getByText('Add the Keboola address first.')).toBeInTheDocument()
  })

  it('never calls an untested source working, and tests it on request', async () => {
    const testKeboola = vi
      .fn()
      .mockResolvedValue({ ok: true, text: 'Agnes reached Keboola and can see 3 buckets.' })
    const c = client({
      testKeboola,
      datasourceSecrets: vi.fn().mockResolvedValue({
        can_store_secrets: true,
        secrets: [{ name: 'KEBOOLA_STORAGE_TOKEN', source: 'vault', has_value: true }],
      }),
    })
    renderIn(
      <AreaConnections
        api={{} as never}
        data={settings('keboola', 'https://connection.example.com')}
        area="data"
        client={c}
      />,
    )
    expect(await screen.findByText('Key saved, not tested')).toBeInTheDocument()
    const keboola = document.getElementById('card-source-keboola') as HTMLElement
    await userEvent.click(within(keboola).getByRole('button', { name: 'Test connection' }))
    expect(await screen.findByText(/can see 3 buckets/)).toBeInTheDocument()
    expect(within(keboola).getByText('Working')).toBeInTheDocument()
  })

  it('shows the real connection and tests it, sending edits to the Data sources page', async () => {
    const testSourceConnection = vi
      .fn()
      .mockResolvedValue({ ok: true, text: 'Agnes reached Keboola (project Sales).' })
    const c = client({
      testSourceConnection,
      sourceConnections: vi.fn().mockResolvedValue([
        {
          id: 'conn-1',
          name: 'Sales project',
          source_type: 'keboola',
          is_default: true,
          config: { stack_url: 'https://connection.example.com' },
          has_secret: true,
        },
      ]),
    })
    renderIn(
      <AreaConnections api={{} as never} data={settings('keboola')} area="data" client={c} />,
    )
    expect(await screen.findByText('Keboola (main data source)')).toBeInTheDocument()
    const keboola = document.getElementById('card-source-keboola') as HTMLElement
    await userEvent.click(within(keboola).getByRole('button', { name: /set up|open|manage/i }))
    expect(
      within(keboola).getByText('https://connection.example.com · key set'),
    ).toBeInTheDocument()
    expect(within(keboola).getByRole('link', { name: 'Data sources page' })).toHaveAttribute(
      'href',
      '/admin/data-sources',
    )
    expect(within(keboola).queryByText('Keboola address')).not.toBeInTheDocument()
    await userEvent.click(within(keboola).getByRole('button', { name: 'Test connection' }))
    expect(await screen.findByText(/project Sales/)).toBeInTheDocument()
    expect(testSourceConnection).toHaveBeenCalledWith('conn-1', 'Keboola')
  })

  it('says when no main source is chosen yet', async () => {
    renderIn(
      <AreaConnections api={{} as never} data={settings('local')} area="data" client={client()} />,
    )
    expect(await screen.findByText(/No main data source is chosen yet/)).toBeInTheDocument()
  })

  it('explains a key set on the server instead of offering a field', async () => {
    const c = client({
      datasourceSecrets: vi.fn().mockResolvedValue({
        can_store_secrets: true,
        secrets: [{ name: 'KEBOOLA_STORAGE_TOKEN', source: 'env', has_value: true }],
      }),
    })
    renderIn(
      <AreaConnections api={{} as never} data={settings('keboola')} area="data" client={c} />,
    )
    await screen.findByText('Keboola (main data source)')
    const keboola = document.getElementById('card-source-keboola') as HTMLElement
    expect(
      within(keboola).getByText(/Set on the server \(KEBOOLA_STORAGE_TOKEN\)/),
    ).toBeInTheDocument()
  })

  it('says when the keys could not be loaded', async () => {
    const c = client({ datasourceSecrets: vi.fn().mockRejectedValue(new Error('boom')) })
    renderIn(
      <AreaConnections api={{} as never} data={settings('keboola')} area="data" client={c} />,
    )
    expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't load the data source keys")
  })
})
