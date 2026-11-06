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
    aiKeySaved: vi.fn().mockResolvedValue(false),
    providerKey: vi.fn().mockResolvedValue({ set: false, configured: true }),
    providerStatuses: vi.fn().mockRejectedValue(new Error('unavailable')),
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

function providerSettings(routing = true): SettingsResponse {
  const base = aiSettings()
  const s = (key: string, value: unknown) =>
    ({ key, value }) as unknown as SettingsResponse['settings'][number]
  return {
    ...base,
    settings: [
      ...base.settings,
      s('features.llm_model_routing_enabled', routing),
      s('ai.providers', {
        'eu-gateway': {
          provider: 'openai_compat',
          base_url: 'https://llm.eu.example.com/v1',
          models: ['mistral-large-2'],
        },
        'openai-eu': { provider: 'openai', models: ['gpt-5-mini'] },
        'eu-vertex': {
          provider: 'vertex',
          vertex: { project_id: 'eu-project' },
          models: ['claude-sonnet-5-5'],
        },
      }),
    ],
  }
}

const keysSaved =
  (...names: string[]) =>
  (name: string) =>
    Promise.resolve({ set: names.includes(name), configured: true })

const providerKeyStatus = keysSaved('openai-eu')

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

  it('stores a new AI key as a secret and leaves the settings untouched', async () => {
    const setAiKey = vi.fn().mockResolvedValue(undefined)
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
    await waitFor(() => expect(setAiKey).toHaveBeenCalledWith('sk-ant-new'))
    expect(save).not.toHaveBeenCalled()
  })

  it("stores a named provider's key under its own name and leaves the AI key alone", async () => {
    const setProviderKey = vi.fn().mockResolvedValue(undefined)
    const setAiKey = vi.fn()
    renderIn(
      <AreaConnections
        api={{} as never}
        data={providerSettings()}
        area="ai"
        client={client({
          providerKey: vi.fn(providerKeyStatus),
          setProviderKey,
          setAiKey,
        })}
      />,
    )
    await userEvent.type(await screen.findByLabelText('eu-gateway key'), 'gateway-secret')
    await userEvent.click(screen.getByRole('button', { name: /Save key/ }))
    await waitFor(() => expect(setProviderKey).toHaveBeenCalledWith('eu-gateway', 'gateway-secret'))
    expect(setAiKey).not.toHaveBeenCalled()
  })

  it("removes only that named provider's key", async () => {
    const removeProviderKey = vi.fn().mockResolvedValue(undefined)
    const removeAiKey = vi.fn()
    renderIn(
      <AreaConnections
        api={{} as never}
        data={providerSettings()}
        area="ai"
        client={client({
          providerKey: vi.fn(providerKeyStatus),
          removeProviderKey,
          removeAiKey,
        })}
      />,
    )
    await open('card-ai-provider-openai-eu')
    await userEvent.click(screen.getByRole('button', { name: 'Remove key…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove key' }))
    await waitFor(() => expect(removeProviderKey).toHaveBeenCalledWith('openai-eu'))
    expect(removeProviderKey).toHaveBeenCalledTimes(1)
    expect(removeAiKey).not.toHaveBeenCalled()
  })

  it('gives a provider that signs in to Google Cloud no card while it holds no key', async () => {
    const providerKey = vi.fn(providerKeyStatus)
    renderIn(
      <AreaConnections
        api={{} as never}
        data={providerSettings()}
        area="ai"
        client={client({ providerKey })}
      />,
    )
    expect(await screen.findByLabelText('eu-gateway key')).toBeInTheDocument()
    await waitFor(() => expect(providerKey).toHaveBeenCalledWith('eu-vertex'))
    expect(screen.queryByText('eu-vertex')).toBeNull()
  })

  it('keeps the card of a Google Cloud provider that holds a key through removing the key', async () => {
    let stored = true
    const removeProviderKey = vi.fn(async (name: string) => {
      if (name === 'eu-vertex') stored = false
    })
    const providerKey = vi.fn(async (name: string) => ({
      set: name === 'eu-vertex' && stored,
      configured: true,
    }))
    renderIn(
      <AreaConnections
        api={{} as never}
        data={providerSettings()}
        area="ai"
        client={client({ providerKey, removeProviderKey })}
      />,
    )
    await open('card-ai-provider-eu-vertex')
    await userEvent.click(screen.getByRole('button', { name: 'Remove key…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove key' }))
    await waitFor(() => expect(removeProviderKey).toHaveBeenCalledWith('eu-vertex'))
    await waitFor(() => expect(screen.queryByLabelText('eu-vertex key')).toBeNull())
    expect(screen.getByText('eu-vertex')).toBeInTheDocument()
  })

  it('shows no named provider, and reads none, while routing is off', async () => {
    const providerKey = vi.fn(providerKeyStatus)
    const providerStatuses = vi.fn().mockResolvedValue({})
    renderIn(
      <AreaConnections
        api={{} as never}
        data={providerSettings(false)}
        area="ai"
        client={client({ providerKey, providerStatuses })}
      />,
    )
    await open(settingAnchor('ai.api_key'))
    expect(screen.queryByLabelText('eu-gateway key')).toBeNull()
    expect(providerKey).not.toHaveBeenCalled()
    expect(providerStatuses).not.toHaveBeenCalled()
  })

  it('says chat cannot answer when it is on without a key', async () => {
    renderIn(
      <AreaConnections
        api={{} as never}
        data={settings('keboola')}
        area="chat"
        client={client()}
      />,
    )
    expect(await screen.findByText("Missing, chat can't answer")).toBeInTheDocument()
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

  it('runs chat through the LLM gateway and stores the key it needs there', async () => {
    const gateway = (keySet: boolean) =>
      readiness(
        {
          llm_provider: 'gateway',
          secrets: {
            anthropic_api_key: { set: false, required: false },
            chat_llm_gateway_switch: { set: true, required: true },
            chat_gateway_base_url: { set: true, required: true },
            chat_gateway_api_key: { set: keySet, required: true },
          },
          missing: keySet ? [] : ['chat_gateway_api_key'],
        },
        { set: false, required: false },
      )
    const saveChatGatewayKey = vi.fn().mockResolvedValue(undefined)
    const saveChatKey = vi.fn()
    const testChatKey = vi
      .fn()
      .mockResolvedValue({ ok: true, text: 'Chat can reach your LLM gateway.' })
    const c = client({
      chatReadiness: vi.fn().mockResolvedValueOnce(gateway(false)).mockResolvedValue(gateway(true)),
      saveChatGatewayKey,
      saveChatKey,
      testChatKey,
    })
    renderIn(
      <AreaConnections api={{} as never} data={settings('keboola')} area="chat" client={c} />,
    )
    expect(await screen.findByText('Chat is missing something')).toBeInTheDocument()
    expect(screen.getByText("Add the gateway's key below.")).toBeInTheDocument()
    expect(screen.queryByLabelText('Anthropic key for chat')).toBeNull()
    await userEvent.type(screen.getByLabelText('LLM gateway key'), 'gateway-secret')
    await userEvent.click(screen.getByRole('button', { name: /Save key/ }))
    await waitFor(() => expect(saveChatGatewayKey).toHaveBeenCalledWith('gateway-secret'))
    expect(saveChatKey).not.toHaveBeenCalled()
    await waitFor(() => expect(testChatKey).toHaveBeenCalledWith(true))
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

  it('reads the keys again on Try again after they could not be loaded', async () => {
    const datasourceSecrets = vi
      .fn()
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValue(NO_SECRETS)
    renderIn(
      <AreaConnections
        api={{} as never}
        data={settings('keboola')}
        area="data"
        client={client({ datasourceSecrets })}
      />,
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Keboola (main data source)')).toBeInTheDocument()
    expect(datasourceSecrets).toHaveBeenCalledTimes(2)
  })
})
