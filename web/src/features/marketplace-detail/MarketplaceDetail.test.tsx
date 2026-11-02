import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import type { FleaViewer, InnerDetail, PluginDetail } from './types'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: string[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const rawUrl = input instanceof Request ? input.url : input.toString()
    const method = init?.method ?? (input instanceof Request ? input.method : 'GET')
    const url = new URL(rawUrl, 'http://localhost')
    calls.push(`${method} ${url.pathname}`)
    const handler = handlers.get(`${method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${method} ${url.pathname}` }, 500)
    return handler(new Request(url, init))
  })
})
afterEach(() => vi.unstubAllGlobals())

const PLUGIN: PluginDetail = {
  source: 'flea',
  entity_id: 'e1',
  plugin_name: 'sales-kit',
  manifest_name: 'sales-kit',
  display_name: 'Sales kit',
  tagline: 'Everything a rep needs',
  publisher_kind: 'user',
  verification_state: 'none',
  description: 'Pipeline helpers.',
  install_count: 3,
  stack_count: 3,
  installed: false,
  installable: false,
  is_required: false,
  visibility_status: 'pending',
  skills: [
    {
      name: 'forecast',
      description: 'Forecast a quarter',
      detail_url: '/marketplace/flea/e1/skill/forecast',
      invocations_30d: 0,
      distinct_users_30d: 0,
      parent_stack_count: 3,
    },
  ],
  agents: [],
  commands: [{ name: 'deal', description: 'Open a deal' }],
  hooks: [],
  mcps: [],
  files: [],
  docs: [],
  content_systems: [],
  use_cases: [],
}

const VIEWER: FleaViewer = {
  entity_id: 'e1',
  type: 'plugin',
  visibility_status: 'pending',
  version_no: 1,
  publisher_kind: 'user',
  verification_state: 'none',
  owner_label: 'Dana',
  trust_level: 'community',
  marketplace_tab: 'community',
  back: { href: '/marketplace?tab=community', label: 'All community plugins' },
  is_owner: true,
  is_admin: false,
  store_verification_enabled: false,
  edit_in_flight: false,
  own_private: false,
  owner_may_withdraw: false,
  versions: [],
  submission: {
    id: 's1',
    status: 'blocked_llm',
    llm_findings: { blocked_by: ['security'], summary: 'Shell out to curl.' },
  },
}

function mount(path: string, route: Partial<Bootstrap['routes'][number]> = {}) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'dana@example.com', name: 'Dana', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: path,
    routes: [{ path, spa: true, ...route }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('marketplace detail — flea plugin', () => {
  it('shows the owner the quarantine verdict, what the plugin holds, and its own back link', async () => {
    handlers.set('GET /api/marketplace/flea/e1/detail', () => json(PLUGIN))
    handlers.set('GET /api/marketplace/flea/e1/viewer', () => json(VIEWER))
    mount('/marketplace/flea/e1')
    expect(await screen.findByRole('heading', { name: 'Sales kit' })).toBeInTheDocument()
    expect(screen.getByText('Quarantined — review flagged issues')).toBeInTheDocument()
    expect(screen.getByText('Shell out to curl.')).toBeVisible()
    expect(screen.getByRole('link', { name: /forecast/ })).toHaveAttribute(
      'href',
      '/marketplace/flea/e1/skill/forecast',
    )
    expect(screen.getByRole('link', { name: /All community plugins/ })).toHaveAttribute(
      'href',
      '/marketplace?tab=community',
    )
    expect(screen.getByRole('button', { name: 'Add to my agents' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('adds an approved plugin to the reader’s agents', async () => {
    let installed = false
    handlers.set('GET /api/marketplace/flea/e1/detail', () =>
      json({ ...PLUGIN, visibility_status: 'approved', installable: true, installed }),
    )
    handlers.set('GET /api/marketplace/flea/e1/viewer', () =>
      json({ ...VIEWER, visibility_status: 'approved', is_owner: false, submission: null }),
    )
    handlers.set('POST /api/store/entities/e1/install', () => {
      installed = true
      return json({ entity_id: 'e1', installed: true })
    })
    mount('/marketplace/flea/e1')
    fireEvent.click(await screen.findByRole('button', { name: 'Add to my agents' }))
    expect(await screen.findByRole('button', { name: 'Remove from my agents' })).toBeInTheDocument()
    expect(calls).toContain('POST /api/store/entities/e1/install')
  })
})

describe('marketplace detail — flea owner and nested items', () => {
  it('opens the builder from Edit on the owner’s own skill', async () => {
    handlers.set('GET /api/marketplace/flea/e1/detail', () =>
      json({ ...PLUGIN, display_name: 'Forecast', visibility_status: 'approved' }),
    )
    handlers.set('GET /api/marketplace/flea/e1/viewer', () =>
      json({ ...VIEWER, type: 'skill', visibility_status: 'approved', submission: null }),
    )
    mount('/marketplace/flea/e1')
    await userEvent.click(await screen.findByRole('button', { name: 'More actions for Forecast' }))
    expect(await screen.findByRole('menuitem', { name: 'Edit' })).toHaveAttribute(
      'href',
      '/skills?edit=e1',
    )
    expect(screen.getByRole('menuitem', { name: 'Edit listing' })).toHaveAttribute(
      'href',
      '/marketplace/flea/e1/edit',
    )
  })

  it('links a skill inside a plugin back to the skills, not to the plugin’s list', async () => {
    const skill: InnerDetail = {
      marketplace_id: '',
      plugin_name: 'sales-kit',
      kind: 'skill',
      name: 'forecast',
      description: 'Forecast a quarter',
      body: '',
      relpath: 'skills/forecast/SKILL.md',
      marketplace_name: '',
      manifest_name: 'sales-kit',
      parent_display_name: 'Sales kit',
      publisher_kind: 'user',
      verification_state: 'none',
      files: [],
      docs: [],
      use_cases: [],
      parent_stack_count: 0,
    }
    handlers.set('GET /api/marketplace/flea/e1/skill/forecast', () => json(skill))
    handlers.set('GET /api/marketplace/flea/e1/viewer', () => json(VIEWER))
    mount('/marketplace/flea/e1/skill/forecast', {
      detail_back: { href: '/library?section=skill', label: 'All skills' },
    })
    expect(await screen.findByRole('link', { name: /All skills/ })).toHaveAttribute(
      'href',
      '/library?section=skill',
    )
    expect(screen.queryByRole('link', { name: /All community plugins/ })).not.toBeInTheDocument()
  })
})

describe('marketplace detail — curated skill', () => {
  it('points at the parent plugin and offers the command to call it', async () => {
    const skill: InnerDetail = {
      marketplace_id: 'acme',
      plugin_name: 'toolbox',
      kind: 'skill',
      name: 'lint',
      description: 'Lint a query',
      body: '',
      relpath: 'skills/lint/SKILL.md',
      marketplace_name: 'Acme',
      manifest_name: 'toolbox',
      parent_display_name: 'Toolbox',
      publisher_kind: 'organization',
      verification_state: 'none',
      files: [{ path: 'SKILL.md', size: 2048 }],
      docs: [],
      use_cases: [],
      parent_stack_count: 0,
    }
    handlers.set('GET /api/marketplace/curated/acme/toolbox/skill/lint', () => json(skill))
    mount('/marketplace/curated/acme/toolbox/skill/lint')
    expect(await screen.findByRole('link', { name: 'Open parent plugin' })).toHaveAttribute(
      'href',
      '/marketplace/curated/acme/toolbox',
    )
    expect(screen.getByText('/toolbox:lint')).toBeInTheDocument()
    expect(screen.getByLabelText('Published by your organization')).toHaveTextContent(
      'Organization',
    )
    expect(screen.getByText('SKILL.md')).toBeInTheDocument()
  })
})
