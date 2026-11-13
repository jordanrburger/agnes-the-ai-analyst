import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { topicHref } from '../../../features/artifact-viewer/DetailsPanel'
import { createAppRouter } from '../../../router'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  window.localStorage.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  threads = []
  window.history.replaceState(null, '', window.location.pathname)
})

const ID = 'a1'
let threads: Record<string, unknown>[] = []

function artifact(level: string, extra: Record<string, unknown> = {}) {
  return {
    id: ID,
    title: 'Q3 revenue review',
    status: 'final',
    head_version: 2,
    url: 'https://artifacts.example.com/p/a1',
    review_url: 'https://artifacts.example.com/p/a1/review',
    raw_url: 'https://artifacts.example.com/p/a1/raw',
    visibility: 'instance',
    viewer: { level, is_admin: false, may_start_chat: true, last_read: null },
    ...extra,
  }
}

function mount(
  level: string,
  extra: Record<string, unknown> = {},
  url = `/artifacts/${ID}`,
  framed = false,
  listed: Record<string, unknown> = {},
) {
  handlers.set(`GET /api/artifacts/${ID}`, () => json(artifact(level, extra)))
  handlers.set(`GET /api/artifacts/${ID}/versions`, () =>
    json({
      data: [
        { number: 2, note: 'Added EMEA', author_name: 'Dana' },
        { number: 1, author_name: 'Dana' },
      ],
      head_version: 2,
      may_publish: true,
      ...listed,
    }),
  )
  handlers.set('GET /api/artifacts/access-requests', () => json({ data: [] }))
  handlers.set(`GET /api/artifacts/${ID}/comments`, () =>
    json({
      data: threads,
      scope: 'all',
      counts: { open: threads.length, addressed: 0, dismissed: 0 },
      may_comment: true,
      may_moderate: true,
    }),
  )
  handlers.set(`POST /api/artifacts/${ID}/embed-codes`, async (req) => {
    const body = (await req.json()) as { versions: number[] }
    return json({ codes: Object.fromEntries(body.versions.map((v) => [String(v), `c${v}`])) })
  })
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const bootstrap: Bootstrap = {
    user: { id: 'u-me', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/artifacts/{artifact_id}',
    routes: [{ path: '/artifacts/{artifact_id}', spa: true }],
    artifacts: { public_links: true, default_visibility: 'instance', host: null, viewer: true },
    ...(framed ? { framed: true } : {}),
  }
  const history = createMemoryHistory({ initialEntries: [url] })
  const router = createAppRouter(
    bootstrap,
    createApiClient('csrf-test', 'http://localhost'),
    history,
  )
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return { history, queryClient }
}

async function readingFrame(): Promise<HTMLIFrameElement> {
  await waitFor(() => expect(document.querySelector('iframe')).not.toBeNull())
  return document.querySelector('iframe')!
}

async function openTab(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(screen.getByRole('button', { name: /^(Side panel|Comments)/ }))
  await user.click(await screen.findByRole('radio', { name: new RegExp(`^${name}`) }))
}

describe('artifact viewer', () => {
  it('gives the owner Share and every link and lifecycle action in ⋯', async () => {
    const user = userEvent.setup()
    mount('owner')
    expect(await screen.findByRole('heading', { name: 'Q3 revenue review' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Share/ })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to Artifacts' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    for (const name of ['Copy link', 'More links', 'Watch…', 'Rename…', 'Rotate link…']) {
      expect(await screen.findByRole('menuitem', { name })).toBeInTheDocument()
    }
    await user.hover(screen.getByRole('menuitem', { name: 'More links' }))
    expect(await screen.findByRole('menuitem', { name: 'Copy review link' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Move to trash' })).toBeInTheDocument()
  })

  it('drops the way back to Artifacts when framed in the Inbox pane', async () => {
    mount('owner', {}, `/artifacts/${ID}`, true)
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    expect(screen.queryByRole('link', { name: 'Back to Artifacts' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Share/ })).toBeInTheDocument()
  })

  it('gives a reader no Share, rename or trash', async () => {
    const user = userEvent.setup()
    mount('read')
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    expect(screen.queryByRole('button', { name: /^Share/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    expect(await screen.findByRole('menuitem', { name: 'Watch…' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Rename…' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Move to trash' })).not.toBeInTheDocument()
  })

  it('keeps the page’s panels and links when the author trims the published document menu', async () => {
    const hidden = { reader_menu_hidden: ['present', 'versions', 'copy_link', 'markdown'] }
    const user = userEvent.setup()
    mount('read', hidden)
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await user.click(screen.getByRole('button', { name: /^(Side panel|Comments)/ }))
    expect(await screen.findByRole('radio', { name: /^Comments/ })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /^Decisions/ })).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: /^Versions/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    expect(await screen.findByRole('menuitem', { name: 'Watch…' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Copy link' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Copy for an AI assistant' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Download Markdown' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Present' })).not.toBeInTheDocument()
    await user.keyboard('{Escape}')
    cleanup()
    mount('manage', hidden)
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    expect(await screen.findByRole('menuitem', { name: 'Present' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: /^(Side panel|Comments)/ }))
    expect(await screen.findByRole('radio', { name: /^Decisions/ })).toBeInTheDocument()
  })

  it('shows a trashed artifact with Restore and its preview hidden', async () => {
    mount('manage', { status: 'trashed' })
    expect(await screen.findByText('In trash', { selector: 'p' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Restore' })).toBeInTheDocument()
    expect(screen.getByText('Hidden while it’s in the trash')).toBeInTheDocument()
  })

  it('lists versions and compares an older one with the current version', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/artifacts/${ID}/diff/1..2`, () =>
      json({
        from: 1,
        to: 2,
        kind: 'markdown',
        stats: { added: 1, removed: 1 },
        unified: '',
        queries_diff: null,
      }),
    )
    handlers.set(`GET /api/artifacts/${ID}/content`, (req) =>
      json({
        content: new URL(req.url).searchParams.get('version') === '1' ? 'old line' : 'new line',
      }),
    )
    mount('read')
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await user.click(await screen.findByRole('button', { name: /^Version 2/ }))
    await user.click(await screen.findByRole('menuitem', { name: 'All versions…' }))
    expect(await screen.findByText(/Added EMEA/)).toBeInTheDocument()
    await user.click(
      screen.getByRole('button', { name: 'Compare version 1 with the current version' }),
    )
    expect(await screen.findByRole('region', { name: 'Compare versions' })).toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Source' }))
    expect(await screen.findByText(/new line/)).toBeInTheDocument()
  })

  it('reads a sub-Page in the canvas, titled by the Page under its artifact', async () => {
    const minted: unknown[] = []
    handlers.set(`GET /api/artifacts/${ID}/page-context`, () =>
      json({ has_pages: true, is_space: false }),
    )
    handlers.set(`GET /api/artifacts/${ID}/pages`, () =>
      json({
        data: [
          { id: 'home', kind: 'home', title: 'Q3 revenue review', head_version: 2 },
          { id: 'p1', kind: 'page', title: 'EMEA detail', head_version: 3, latest_version: 3 },
        ],
      }),
    )
    mount('read', {}, `/artifacts/${ID}?page=p1`)
    handlers.set(`POST /api/artifacts/${ID}/embed-codes`, async (req) => {
      minted.push(await req.json())
      return json({ codes: { '3': 'c3' } })
    })
    expect(await screen.findByRole('heading', { name: 'EMEA detail' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Q3 revenue review' })).toHaveAttribute(
      'href',
      `/artifacts/${ID}`,
    )
    expect(screen.queryByRole('button', { name: /^Version 2/ })).not.toBeInTheDocument()
    await waitFor(() => expect(minted).toEqual([{ versions: [3], page_id: 'p1', purpose: 'view' }]))
    await waitFor(() =>
      expect(document.querySelector('iframe')?.getAttribute('src')).toBe(
        'https://artifacts.example.com/p/a1/pages/p1/v/3/embed?c=c3&view=1',
      ),
    )
  })

  it('says when a sub-Page is gone and offers the artifact instead', async () => {
    handlers.set(`GET /api/artifacts/${ID}/page-context`, () =>
      json({ has_pages: true, is_space: false }),
    )
    handlers.set(`GET /api/artifacts/${ID}/pages`, () =>
      json({ data: [{ id: 'home', kind: 'home', title: 'Q3 revenue review', head_version: 2 }] }),
    )
    mount('read', {}, `/artifacts/${ID}?page=gone`)
    expect(await screen.findByText('This page isn’t here')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open Q3 revenue review' })).toBeInTheDocument()
  })

  it('lands a #pd-access link on Share for the owner', async () => {
    window.history.replaceState(null, '', '#pd-access')
    mount('owner')
    expect(await screen.findByRole('dialog', { name: /Share/ })).toBeInTheDocument()
    window.history.replaceState(null, '', window.location.pathname)
  })

  it('lands a #pd-tags link on My labels in Details', async () => {
    window.history.replaceState(null, '', '#pd-tags')
    handlers.set(`GET /api/artifacts/${ID}/links`, () =>
      json({ related: [], references: [], referenced_by: [] }),
    )
    handlers.set('GET /api/artifacts/tags', () => json({ data: [] }))
    mount('read')
    expect(await screen.findByText('My labels')).toBeInTheDocument()
    window.history.replaceState(null, '', window.location.pathname)
  })

  it('compares versions from the version menu', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/artifacts/${ID}/diff/1..2`, () =>
      json({
        from: 1,
        to: 2,
        kind: 'markdown',
        stats: { added: 1, removed: 0 },
        unified: '',
        queries_diff: null,
      }),
    )
    handlers.set(`GET /api/artifacts/${ID}/content`, () => json({ content: 'line' }))
    mount('read')
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await user.click(await screen.findByRole('button', { name: /^Version 2/ }))
    await user.click(await screen.findByRole('menuitem', { name: 'Compare versions…' }))
    expect(await screen.findByRole('region', { name: 'Compare versions' })).toBeInTheDocument()
  })

  it('shows recorded decisions and the facts in Details', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/artifacts/${ID}/decisions`, () =>
      json({
        data: [
          {
            id: 'd1',
            artifact_id: ID,
            title: 'Report EMEA at constant currency',
            statement: 'Both at actual and at Q2 FX.',
            rationale: '',
            outcome: 'accepted',
            decided_at: '2026-10-15T12:00:00Z',
            created_at: '2026-10-15T12:00:00Z',
            updated_at: '2026-10-15T12:00:00Z',
            superseded: false,
            source_threads: [],
            version_number: 2,
          },
        ],
        may_manage: true,
      }),
    )
    handlers.set(`GET /api/artifacts/${ID}/links`, () =>
      json({ related: [], references: [], referenced_by: [] }),
    )
    handlers.set('GET /api/artifacts/tags', () => json({ data: [] }))
    mount('owner', { head_summary: 'Q3 by region.', head_keywords: ['revenue'] })
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await openTab(user, 'Decisions')
    expect(await screen.findByText('Report EMEA at constant currency')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Record a decision' })).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: /^Details/ })).not.toBeInTheDocument()
    cleanup()
    mount('read', { head_summary: 'Q3 by region.', head_keywords: ['revenue'] })
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    await user.click(await screen.findByRole('menuitem', { name: 'Details…' }))
    await user.click(await screen.findByRole('button', { name: /^Details/ }))
    expect(await screen.findByText('Q3 by region.')).toBeInTheDocument()
    expect(screen.getByText('Your role')).toBeInTheDocument()
    expect(screen.getByText('Nothing linked to or from it yet.')).toBeInTheDocument()
  })

  it('opens Settings from ⋯ with its sections and no Save', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/artifacts/${ID}/data-settings`, () =>
      json({
        data_mode: 'none',
        refresh_min_interval_s: 3600,
        remote_allowed: false,
        public_snapshot_allowed: false,
        share_generation: 0,
      }),
    )
    handlers.set(`GET /api/artifacts/${ID}/data`, () =>
      json({
        mode: 'none',
        queries: [],
        generation: 0,
        refresh_min_interval_s: 3600,
        can_refresh: false,
        snapshots: {},
      }),
    )
    handlers.set(`GET /api/artifacts/${ID}/reads`, () =>
      json({
        readers: [],
        recent: [],
        summary: { readers: 0, unique_readers: 0, anonymous: 0, total: 0, by_version: {} },
      }),
    )
    handlers.set(`GET /api/artifacts/${ID}/webhooks`, () => json({ data: [] }))
    handlers.set(`GET /api/artifacts/${ID}/watches`, () => json({ data: [] }))
    mount('owner', {
      settings: {
        reach: { who: { text: 'Only you' }, data: { text: 'No live data.' }, checks: [] },
        public_links: true,
        chat_switch: false,
        chat_agent_options: [],
        chat_questions_max: 5,
        chat_question_max_chars: 200,
        reader_menu_items: [],
        cadence_choices: [{ value: '3600', label: 'Hourly' }],
        backing_accounts: [],
        other_service_accounts: 0,
        remote_tables_available: false,
      },
    })
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    await user.click(await screen.findByRole('menuitem', { name: 'Settings…' }))
    expect(await screen.findByText('Lifecycle')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Rename…' })).toBeInTheDocument()
    const sections = screen.getByRole('navigation', { name: 'Sections' })
    const names = within(sections)
      .getAllByRole('button')
      .map((b) => b.textContent ?? '')
    for (const name of [
      'General',
      'Access',
      'Details',
      'Versions',
      'Reader view',
      'Live data',
      'Notifications',
      'Ownership',
    ])
      expect(names.some((n) => n.startsWith(name))).toBe(true)
    for (const gone of ['Comments', 'Analytics', 'Webhooks'])
      expect(names.some((n) => n.startsWith(gone))).toBe(false)
    await userEvent.setup().click(within(sections).getByRole('button', { name: /^Access/ }))
    expect(await screen.findByText('Sharing')).toBeInTheDocument()
    expect(screen.getByText('Comments')).toBeInTheDocument()
    expect(screen.getByText('Record who opens it')).toBeInTheDocument()
    await userEvent.setup().click(within(sections).getByRole('button', { name: /^Reader view/ }))
    expect(await screen.findByText('Show document menu')).toBeInTheDocument()
    expect(screen.queryByText('Lifecycle')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
    await userEvent.setup().click(within(sections).getByRole('button', { name: /^Versions/ }))
    expect(await screen.findByRole('button', { name: 'Actions for version 1' })).toBeInTheDocument()
  })

  describe('editing', () => {
    const editor = (edit: Record<string, unknown> | null, level = 'manage') => ({
      status: 'draft',
      viewer: { level, is_admin: false, may_start_chat: true, last_read: null, edit },
    })

    it('opens the web editor from Edit in the bar, and shows no Edit to a reader', async () => {
      const assign = vi.fn()
      vi.stubGlobal('location', { ...window.location, assign })
      handlers.set('POST /api/artifacts/working-copies', async (req) => {
        expect(await req.json()).toEqual({ artifact_id: ID })
        return json({ id: 'wc1' }, 201)
      })
      const user = userEvent.setup()
      mount('manage', editor({ state: 'edit', route: 'editor' }))
      await screen.findByRole('heading', { name: 'Q3 revenue review' })
      await user.click(screen.getByRole('button', { name: 'Edit' }))
      await waitFor(() => expect(assign).toHaveBeenCalledWith('/artifacts/edit/wc1'))
      cleanup()
      mount('read', editor(null, 'read'))
      await screen.findByRole('heading', { name: 'Q3 revenue review' })
      expect(screen.queryByRole('button', { name: /^Edit/ })).not.toBeInTheDocument()
    })

    it('discards the caller’s unpublished changes from the note', async () => {
      let deleted = ''
      handlers.set('GET /api/artifacts/working-copies', () =>
        json({ data: [{ id: 'wc9', artifact_id: ID, revision: 3 }], has_more: false }),
      )
      handlers.set('DELETE /api/artifacts/working-copies/wc9', (req) => {
        deleted = new URL(req.url).searchParams.get('expected_revision') ?? 'none'
        return new Response(null, { status: 204 })
      })
      const user = userEvent.setup()
      mount(
        'manage',
        editor({ state: 'edit', route: 'editor', draft_saved_at: new Date().toISOString() }),
      )
      await user.click(await screen.findByRole('button', { name: 'Discard…' }))
      await user.click(await screen.findByRole('button', { name: 'Discard' }))
      await waitFor(() => expect(deleted).toBe('3'))
    })

    it('says unpublished changes wait, offers Continue editing in the bar and Discard in the note', async () => {
      handlers.set('POST /api/artifacts/working-copies', () => json({ id: 'wc3' }, 200))
      const user = userEvent.setup()
      const { history } = mount(
        'manage',
        editor({ state: 'edit', route: 'editor', draft_saved_at: new Date().toISOString() }),
      )
      expect(await screen.findByText('You have unpublished changes')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Discard…' })).toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Continue editing' }))
      await waitFor(() => expect(history.location.pathname).toBe('/artifacts/edit/wc3'))
    })

    it('links Edit with Agnes when the editor cannot keep the page, and says why', async () => {
      mount(
        'manage',
        editor({
          state: 'edit',
          route: 'agnes',
          reason: 'it uses HTML inside its text',
          agnes_url: '/chat?q=edit',
        }),
      )
      const link = await screen.findByRole('link', { name: 'Edit with Agnes' })
      expect(link).toHaveAttribute('href', '/chat?q=edit')
    })

    it('opens Settings from Reopen as draft to edit on a Final artifact', async () => {
      const user = userEvent.setup()
      mount('manage', { viewer: editor({ state: 'final', route: 'editor' }).viewer })
      await screen.findByRole('heading', { name: 'Q3 revenue review' })
      await user.click(screen.getByRole('button', { name: 'Reopen as draft to edit' }))
      expect(await screen.findByRole('dialog')).toBeInTheDocument()
    })

    it('opens the editor at once from a link with edit=1 and drops it from the address', async () => {
      const assign = vi.fn()
      window.history.replaceState(null, '', `/artifacts/${ID}?edit=1`)
      vi.stubGlobal('location', { ...window.location, assign })
      handlers.set('POST /api/artifacts/working-copies', () => json({ id: 'wc2' }, 201))
      const { history } = mount(
        'manage',
        editor({ state: 'edit', route: 'editor' }),
        `/artifacts/${ID}?edit=1`,
      )
      await waitFor(() => expect(history.location.pathname).toBe('/artifacts/edit/wc2'))
      expect(history.location.search).not.toContain('edit=1')
      vi.unstubAllGlobals()
      window.history.replaceState(null, '', '/')
    })
  })

  it('shows open comments on the bar, and replies to and resolves one on its card', async () => {
    threads = [
      {
        id: 't1',
        kind: 'passage',
        status: 'open',
        version_number: 2,
        selector: { exact: 'Revenue grew 12%', prefix: '', suffix: '' },
        body: 'Can we add APAC?',
        author_name: 'Dana',
        replies: [],
      },
    ]
    const replies: unknown[] = []
    const patches: unknown[] = []
    handlers.set(`POST /api/artifacts/${ID}/comments/t1/replies`, async (req) => {
      replies.push(await req.json())
      return json({ id: 'r1' }, 201)
    })
    handlers.set(`PATCH /api/artifacts/${ID}/comments/t1`, async (req) => {
      patches.push(await req.json())
      return json({ id: 't1' })
    })
    const user = userEvent.setup()
    mount('manage')
    await user.click(await screen.findByRole('button', { name: 'Comments, 1 open' }))
    expect(await screen.findByText('Can we add APAC?')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Reply' }))
    await user.type(screen.getByPlaceholderText('Reply…'), 'Adding it')
    await user.click(screen.getByRole('button', { name: 'Reply' }))
    await waitFor(() => expect(replies).toEqual([{ body: 'Adding it' }]))
    await user.click(screen.getByRole('button', { name: 'Resolve' }))
    await waitFor(() => expect(patches).toEqual([{ status: 'addressed', addressed_in_version: 2 }]))
  })

  it('links a public tag to the list filtered by it, in the editor’s format', () => {
    expect(topicHref('web-editor')).toBe('/artifacts?topic=%22web-editor%22')
    expect(topicHref('1.0')).toBe('/artifacts?topic=%221.0%22')
    expect(topicHref('a,b')).toBe('/artifacts?topic=%22a%5C%5C%2Cb%22')
  })
})

describe('artifact viewer reading', () => {
  afterEach(() => {
    document.getElementById('agnes-bootstrap')?.remove()
    window.history.replaceState(null, '', window.location.pathname)
  })

  function embedsSwitch(on: boolean) {
    const bootstrap = document.createElement('script')
    bootstrap.id = 'agnes-bootstrap'
    bootstrap.type = 'application/json'
    bootstrap.textContent = JSON.stringify({ switches: { artifact_embeds: on } })
    document.head.append(bootstrap)
  }

  const play = {
    type: 'agnes:embed-play',
    v: 1,
    provider: 'youtube',
    fields: { id: 'dQw4w9WgXcQ' },
    title: 'Demo',
  }

  function post(source: Window | null, data: unknown) {
    act(() => {
      window.dispatchEvent(new MessageEvent('message', { data, source }))
    })
  }

  const frameSrc = () => document.querySelector('iframe')?.getAttribute('src') ?? ''

  it('frames the document with downloads allowed and never the same origin or forms', async () => {
    mount('read')
    const tokens = (await readingFrame()).getAttribute('sandbox')!.split(/\s+/)
    for (const required of [
      'allow-scripts',
      'allow-popups',
      'allow-popups-to-escape-sandbox',
      'allow-downloads',
    ])
      expect(tokens).toContain(required)
    for (const forbidden of ['allow-same-origin', 'allow-forms', 'allow-top-navigation'])
      expect(tokens).not.toContain(forbidden)
  })

  it('asks before playing a video the document requested, and plays it on Play', async () => {
    embedsSwitch(true)
    const user = userEvent.setup()
    mount('read')
    const frame = await readingFrame()
    post(window, play)
    post(frame.contentWindow, { ...play, fields: { id: 'bad' } })
    expect(screen.queryByRole('dialog', { name: /YouTube/ })).not.toBeInTheDocument()
    post(frame.contentWindow, play)
    const dialog = await screen.findByRole('dialog', { name: /YouTube/ })
    expect(within(dialog).queryByTitle('YouTube player')).not.toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Play' }))
    expect(within(dialog).getByTitle('YouTube player')).toHaveAttribute(
      'src',
      'https://artifacts.example.com/_embed/play?p=youtube&id=dQw4w9WgXcQ',
    )
  })

  it('opens no player while embeds are off', async () => {
    embedsSwitch(false)
    mount('read')
    const frame = await readingFrame()
    post(frame.contentWindow, play)
    expect(screen.queryByRole('dialog', { name: /YouTube/ })).not.toBeInTheDocument()
  })

  it('keeps the version being read when a new one is published, until the reader shows it', async () => {
    const user = userEvent.setup()
    const { queryClient } = mount('read')
    await waitFor(() => expect(frameSrc()).toContain('c=c2'))
    handlers.set(`GET /api/artifacts/${ID}`, () => json(artifact('read', { head_version: 3 })))
    await act(() => queryClient.invalidateQueries({ queryKey: ['artifact-viewer', ID] }))
    expect(await screen.findByText('v3 has been published')).toBeInTheDocument()
    expect(frameSrc()).toContain('c=c2')
    await user.click(screen.getByRole('button', { name: 'Show it' }))
    await waitFor(() => expect(frameSrc()).toContain('c=c3'))
  })

  it('records as read only the version shown, not one published while reading', async () => {
    const user = userEvent.setup()
    const seenVersion = () =>
      (
        JSON.parse(window.localStorage.getItem(`agnes.artifact.seen.${ID}`) ?? '{}') as {
          version?: number
        }
      ).version
    const { queryClient } = mount('read')
    await waitFor(() => expect(frameSrc()).toContain('c=c2'))
    await waitFor(() => expect(seenVersion()).toBe(2))
    handlers.set(`GET /api/artifacts/${ID}`, () => json(artifact('read', { head_version: 3 })))
    await act(() => queryClient.invalidateQueries({ queryKey: ['artifact-viewer', ID] }))
    expect(await screen.findByText('v3 has been published')).toBeInTheDocument()
    expect(seenVersion()).toBe(2)
    await user.click(screen.getByRole('button', { name: 'Show it' }))
    await waitFor(() => expect(seenVersion()).toBe(3))
  })

  it('opens the version the API gives a reader and marks the readers’ version for a manager', async () => {
    const minted: unknown[] = []
    mount('read', { head_version: 1 })
    handlers.set(`POST /api/artifacts/${ID}/embed-codes`, async (req) => {
      minted.push(await req.json())
      return json({ codes: { '1': 'c1' } })
    })
    await waitFor(() => expect(minted).toEqual([{ versions: [1], purpose: 'view' }]))
    cleanup()
    const user = userEvent.setup()
    mount('manage', {}, `/artifacts/${ID}`, false, { reader_version: 1 })
    await user.click(await screen.findByRole('button', { name: /Readers see v1\./ }))
    expect(
      await screen.findByRole('menuitem', { name: /^Version 1 · Readers see this version/ }),
    ).toBeInTheDocument()
  })

  it('opens a live version a reader asked for beyond their default, and the default otherwise', async () => {
    const minted: unknown[] = []
    const record = () =>
      handlers.set(`POST /api/artifacts/${ID}/embed-codes`, async (req) => {
        const body = (await req.json()) as { versions: number[] }
        minted.push(body.versions)
        return json({ codes: Object.fromEntries(body.versions.map((v) => [String(v), `c${v}`])) })
      })
    window.history.replaceState(null, '', '?version=2')
    mount('read', { head_version: 1 }, `/artifacts/${ID}?version=2`)
    record()
    await waitFor(() => expect(frameSrc()).toContain('c=c2'))
    expect(minted).toEqual([[2]])
    cleanup()
    minted.length = 0
    window.history.replaceState(null, '', '?version=7')
    mount('read', { head_version: 1 }, `/artifacts/${ID}?version=7`)
    record()
    await waitFor(() => expect(frameSrc()).toContain('c=c1'))
    expect(minted).toEqual([[1]])
  })

  it('shows a reader that it is a draft', async () => {
    mount('read', { status: 'draft' })
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    expect(screen.getAllByText('Draft').length).toBeGreaterThan(0)
  })

  it('tells a reader that a Final artifact has expired', async () => {
    mount('read', { expires_at: '2026-01-10T00:00:00Z' })
    expect(await screen.findByText(/^Expired on /)).toBeInTheDocument()
    expect(screen.getByText(/The content may be out of date/)).toBeInTheDocument()
  })

  it('sends a reader of a password-protected link to unlock it on its own page', async () => {
    mount('read', { has_password: true, visibility: 'public' })
    expect(await screen.findByRole('link', { name: /Open to unlock/ })).toHaveAttribute(
      'href',
      'https://artifacts.example.com/p/a1?reader=1',
    )
    expect(document.querySelector('iframe')).toBeNull()
    cleanup()
    mount('manage', { has_password: true, visibility: 'public' })
    await readingFrame()
  })

  it('carries a section link into the document', async () => {
    window.history.replaceState(null, '', '#q3-totals')
    mount('read')
    await waitFor(() =>
      expect(frameSrc()).toBe('https://artifacts.example.com/p/a1/v/2/embed?c=c2&view=1#q3-totals'),
    )
  })
})
