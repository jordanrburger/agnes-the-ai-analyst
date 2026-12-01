import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import type { HomeAgent, HomePage } from '../features/home/api'
import { createAppRouter } from '../router'

const CLOUD = ['claude-desktop', 'claude-ai', 'chatgpt']

function agent(id: string): HomeAgent {
  return { id, label: id, capability: 'connector', hint: '', icon_url: null, connect_guide: true }
}

function home(connectorUi: boolean): HomePage {
  const ids = ['claude-code', 'codex', 'cursor', ...CLOUD]
  return {
    onboarded: false,
    is_admin: false,
    workspace_dir: '~/acme',
    workspace_launcher_word: 'acme',
    automode: false,
    status_frame: false,
    overview_html: '',
    news_intro_html: '',
    agents: ids.filter((id) => connectorUi || !CLOUD.includes(id)).map(agent),
    example_prompts: [],
    setup_script: '',
    mcp_connector_ui: connectorUi,
    cli_profile_name: 'acme',
    macos_app_download: false,
    macos_app_connect_url: null,
  }
}

let page: HomePage
beforeEach(() => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(new Request(input, init).url)
    const found = url.pathname === '/api/home'
    return new Response(JSON.stringify(found ? page : {}), {
      status: found ? 200 : 404,
      headers: { 'Content-Type': 'application/json' },
    })
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(connectorUi: boolean, entry: string) {
  page = home(connectorUi)
  const bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme', brand: 'Acme', brand_short: 'Acme' },
    route: '/connect',
    routes: [{ path: '/connect', spa: true }],
    switches: { connect_page: true },
  } as Bootstrap
  const router = createAppRouter(
    bootstrap,
    createApiClient('csrf-test', 'http://localhost'),
    createMemoryHistory({ initialEntries: [entry] }),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

async function choices() {
  await screen.findByRole('radio', { name: /Claude Code/ })
  return screen.getAllByRole('radio').map((radio) => radio.textContent)
}

describe('/connect choices', () => {
  it('offers the Claude connector, recommended, when the connector UI is on', async () => {
    mount(true, '/connect')
    expect(await choices()).toEqual(['Claude', 'Claude Code', 'Other tools', 'Terminal'])
    expect(screen.getByText(/^Recommended/)).toBeTruthy()
  })

  it('offers only in-network setups when the connector UI is off', async () => {
    const view = mount(false, '/connect')
    expect(await choices()).toEqual(['Claude Code', 'Other tools', 'Terminal'])
    expect(screen.queryByText(/Recommended/)).toBeNull()
    expect(screen.getByRole('radio', { name: /Claude Code/ }).getAttribute('aria-checked')).toBe(
      'true',
    )
    expect(view.container.textContent).not.toContain('chatgpt')
  })

  it('lands a Claude connector link on Claude Code when the connector UI is off', async () => {
    const view = mount(false, '/connect?tool=claude')
    expect(await choices()).not.toContain('Claude')
    expect(screen.getByRole('radio', { name: /Claude Code/ }).getAttribute('aria-checked')).toBe(
      'true',
    )
    expect(view.container.textContent).not.toContain('Connectors')
  })
})
