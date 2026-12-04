import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { topicHref } from '../../../features/artifact-viewer/DetailsPanel'
import { dayAndClock } from '../../../patterns'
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

beforeAll(async () => {
  await Promise.all([
    import('../../../features/artifact-viewer/useArtifactViewer'),
    import('../../../features/artifact-detail/useArtifactDetailPage'),
    import('../../../patterns'),
  ])
}, 60000)

function mount(
  level: string,
  extra: Record<string, unknown> = {},
  url = `/artifacts/${ID}`,
  framed = false,
  listed: Record<string, unknown> = {},
  switches?: Bootstrap['switches'],
  settings: Partial<NonNullable<Bootstrap['artifacts']>> = {},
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
    artifacts: {
      public_links: true,
      default_visibility: 'instance',
      host: null,
      viewer: true,
      ...settings,
    },
    ...(framed ? { framed: true } : {}),
    ...(switches ? { switches } : {}),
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

describe('what changed after the document opened with the page', () => {
  afterEach(() => {
    cleanup()
    delete window.__agnesArtifactFrame
  })

  it('counts from the visit before this one, and from the server otherwise', async () => {
    document.cookie = 'agnes_ident=me'
    const now = { version: 2, at: new Date().toISOString() }
    const viewer = { level: 'read', is_admin: false, may_start_chat: true, last_read: now }
    window.__agnesArtifactFrame = {
      artifact: ID,
      identity: 'me',
      version: 2,
      lang: null,
      src: 'https://artifacts.example.com/p/a1/v/2/embed?c=k',
      ticket: 't',
      hash: '',
      contents: false,
      last_read: { version: 1, at: new Date(Date.now() - 86_400_000).toISOString() },
      started: true,
      at: Date.now(),
      state: 'gone',
      iframe: null,
      loaded: false,
      snapshot: { bridge: null, ready: false, fallback: false, hint: null },
      place: () => undefined,
      stop: () => undefined,
      dispose: () => undefined,
    }
    mount('read', { viewer })
    expect(await screen.findByRole('button', { name: 'Highlight changes' })).toBeInTheDocument()
    cleanup()
    window.localStorage.clear()
    mount('read', { viewer })
    await readingFrame()
    expect(screen.queryByRole('button', { name: 'Highlight changes' })).toBeNull()
  })
})

describe('artifact viewer', () => {
  it('gives the owner Share and every link and lifecycle action in ⋯', async () => {
    const user = userEvent.setup()
    mount('owner')
    expect(await screen.findByRole('heading', { name: 'Q3 revenue review' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Share/ })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to Artifacts' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    for (const name of ['Copy link', 'More links', 'Watch…', 'Rename…', 'Reset link…']) {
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
    expect(screen.getByRole('link', { name: /^Open full page/ })).toHaveAttribute(
      'href',
      `/artifacts/${ID}?standalone=1`,
    )
  })

  it('keeps a Full page artifact inside the Inbox pane', async () => {
    mount('read', { open_as: 'full_page' }, `/artifacts/${ID}`, true)
    await readingFrame()
    expect(screen.queryByText('Opening full page…')).toBeNull()
    expect(screen.getByRole('heading', { name: 'Q3 revenue review' })).toBeInTheDocument()
  })

  it('gives a reader no Share, rename or trash', async () => {
    const user = userEvent.setup()
    mount('read')
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    expect(screen.queryByRole('button', { name: /^Share/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    expect(await screen.findByRole('menuitem', { name: 'Details…' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Rename…' })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Move to trash' })).not.toBeInTheDocument()
  })

  it('keeps the page’s panels when the author trims the published document menu', async () => {
    const hidden = { reader_menu_hidden: ['present', 'versions', 'copy_link', 'markdown'] }
    const user = userEvent.setup()
    mount('read', hidden)
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await user.click(screen.getByRole('button', { name: /^(Side panel|Comments)/ }))
    expect(await screen.findByRole('radio', { name: /^Comments/ })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /^Decisions/ })).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: /^Versions/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    expect(await screen.findByRole('menuitem', { name: 'Details…' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Copy link' })).not.toBeInTheDocument()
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
        'https://artifacts.example.com/p/a1/pages/p1/v/3/embed?c=c3&view=1&scheme=light',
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

  it('lands an #access-requests link on Share for the owner', async () => {
    window.history.replaceState(null, '', '#access-requests')
    mount('owner')
    expect(await screen.findByRole('dialog', { name: /Share/ })).toBeInTheDocument()
  })

  it('ignores an #access-requests link for someone who cannot manage sharing', async () => {
    window.history.replaceState(null, '', '#access-requests')
    mount('edit')
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    expect(screen.queryByRole('dialog', { name: /Share/ })).not.toBeInTheDocument()
  })

  it('says the artifact is unavailable without telling deleted from no access', async () => {
    mount('read')
    handlers.set(`GET /api/artifacts/${ID}`, () =>
      json({ detail: { error: 'artifact_not_found' } }, 404),
    )
    expect(await screen.findByText('This artifact isn’t available to you')).toBeInTheDocument()
    expect(screen.getByText(/you may not have access/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to Artifacts' })).toHaveAttribute(
      'href',
      '/artifacts',
    )
  })

  it('counts one open in Recently opened per visit, not per version or re-render', async () => {
    const opened = vi.fn(() => new Response(null, { status: 204 }))
    handlers.set(`POST /api/artifacts/${ID}/opened`, opened)
    const { history } = mount(
      'read',
      {},
      `/artifacts/${ID}`,
      false,
      {},
      {
        plugins_destination: false,
        artifact_recently_opened: true,
      },
    )
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await waitFor(() => expect(opened).toHaveBeenCalledTimes(1))
    history.push(`/artifacts/${ID}?version=1`)
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(opened).toHaveBeenCalledTimes(1)
  })

  it('counts no open while Recently opened is off or the artifact is in the trash', async () => {
    const opened = vi.fn(() => new Response(null, { status: 204 }))
    handlers.set(`POST /api/artifacts/${ID}/opened`, opened)
    mount('read')
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    cleanup()
    mount(
      'owner',
      { status: 'trashed' },
      `/artifacts/${ID}`,
      false,
      {},
      {
        plugins_destination: false,
        artifact_recently_opened: true,
      },
    )
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(opened).not.toHaveBeenCalled()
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

  function stubSettings() {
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
    return {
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
    }
  }

  it('opens Settings from ⋯ with its sections and no Save', async () => {
    const user = userEvent.setup()
    mount('owner', { settings: stubSettings() })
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

  it('leaves Status, Valid until and reminders out of Settings while Draft/Final is off', async () => {
    const user = userEvent.setup()
    mount('owner', { status: null, settings: stubSettings() }, undefined, false, {}, undefined, {
      status_enabled: false,
    })
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    await user.click(await screen.findByRole('menuitem', { name: 'Settings…' }))
    expect(await screen.findByRole('button', { name: 'Rename…' })).toBeInTheDocument()
    expect(screen.queryByText('Lifecycle')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Valid until')).not.toBeInTheDocument()
    expect(screen.queryByText('Remind before it expires (days)')).not.toBeInTheDocument()
  })

  it('gives an owner no status control while Draft/Final is off, and keeps it while on', async () => {
    mount('owner', { status: null }, undefined, false, {}, undefined, { status_enabled: false })
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    expect(screen.queryByRole('button', { name: /Change status$/ })).not.toBeInTheDocument()
    expect(screen.queryByText('Draft')).not.toBeInTheDocument()
    cleanup()
    mount('owner')
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    expect(screen.getByRole('button', { name: 'Status: Final. Change status' })).toBeInTheDocument()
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

  it('shows a reader no Draft, Final or validity while the instance turns them off', async () => {
    mount(
      'read',
      { status: null, expires_at: '2026-01-10T00:00:00Z' },
      undefined,
      false,
      {},
      undefined,
      { status_enabled: false },
    )
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    expect(screen.queryByText('Draft')).not.toBeInTheDocument()
    expect(screen.queryByText('Final')).not.toBeInTheDocument()
    expect(screen.queryByText(/^Expired on /)).not.toBeInTheDocument()
  })

  it('loads a password-protected link in the viewer and lets the frame ask for the password', async () => {
    mount('read', { has_password: true, visibility: 'public' })
    await readingFrame()
    expect(screen.queryByRole('link', { name: /Open to unlock/ })).toBeNull()
    cleanup()
    mount('manage', { has_password: true, visibility: 'public' })
    await readingFrame()
  })

  it('carries the link’s campaign tags into the reading frame so its visit is labelled', async () => {
    const tagged = '?utm_source=newsletter&utm_medium=%01bad&utm_campaign=q3'
    const minted: unknown[] = []
    window.history.replaceState(null, '', tagged)
    mount('read', {}, `/artifacts/${ID}${tagged}`)
    handlers.set(`POST /api/artifacts/${ID}/embed-codes`, async (req) => {
      minted.push(await req.json())
      return json({ codes: { '2': 'c2' } })
    })
    await waitFor(() =>
      expect(frameSrc()).toBe(
        'https://artifacts.example.com/p/a1/v/2/embed?c=c2&view=1&utm_source=newsletter&utm_campaign=q3&scheme=light',
      ),
    )
    expect(minted).toEqual([{ versions: [2], purpose: 'view' }])
  })

  it('carries a section link into the document', async () => {
    window.history.replaceState(null, '', '#q3-totals')
    mount('read')
    await waitFor(() =>
      expect(frameSrc()).toBe(
        'https://artifacts.example.com/p/a1/v/2/embed?c=c2&view=1&scheme=light#q3-totals',
      ),
    )
  })
})

describe('artifact viewer parity with the reader', () => {
  const READER = 'https://artifacts.example.com'

  function fromFrame(frame: HTMLIFrameElement | Window | null, data: unknown, origin = 'null') {
    const source = frame instanceof HTMLIFrameElement ? frame.contentWindow : frame
    act(() => {
      window.dispatchEvent(new MessageEvent('message', { data, source, origin }))
    })
  }

  async function settled() {
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)))
  }

  async function frameHasData() {
    const frame = await readingFrame()
    await settled()
    fromFrame(frame, { type: 'pub-data' })
  }

  function activation(isActive: boolean | null) {
    Object.defineProperty(navigator, 'userActivation', {
      configurable: true,
      value: isActive === null ? undefined : { isActive },
    })
  }

  afterEach(() => {
    Reflect.deleteProperty(navigator, 'userActivation')
  })

  function dataStatus(over: Record<string, unknown> = {}) {
    return {
      mode: 'viewer',
      version: 2,
      reader: 'self',
      frame: { state: 'connected' },
      can_refresh: true,
      has_fetches: false,
      refreshed_at: '2026-11-13T10:00:00Z',
      refusals: [],
      missing_columns: [],
      ...over,
    }
  }

  it('builds Connect from the server’s source id and shows nothing a frame message says', async () => {
    handlers.set(`GET /api/artifacts/${ID}/data-status`, () =>
      json(
        dataStatus({
          refusals: [
            { query: 'mrr', kind: 'needs_connection', source: 'Salesforce', source_id: 'sfdc' },
            { query: 'churn', kind: 'needs_connection', source: 'Salesforce', source_id: 'sfdc' },
            { kind: 'needs_connection', source: 'Ledger', source_id: 'https://evil.example.com' },
            {
              query: 'mrr',
              kind: 'budget_exhausted',
              source: 'Salesforce',
              source_id: 'sfdc',
              refreshed_at: '2026-11-13T10:00:00Z',
            },
            {
              query: 'churn',
              kind: 'budget_exhausted',
              source: 'Salesforce',
              source_id: 'sfdc',
              refreshed_at: '2026-11-11T08:00:00Z',
            },
          ],
        }),
      ),
    )
    mount('read', { data_mode: 'viewer' })
    await frameHasData()
    expect(await screen.findByRole('link', { name: /^Connect Salesforce/ })).toHaveAttribute(
      'href',
      '/settings/connections?source=sfdc',
    )
    expect(screen.getAllByText('Connect Salesforce to see these numbers.')).toHaveLength(1)
    expect(screen.getByText('Connect Ledger to see these numbers.')).toBeInTheDocument()
    expect(screen.getAllByText(/^Daily limit reached/)).toHaveLength(1)
    expect(screen.getByText(/^Daily limit reached/)).toHaveTextContent(
      dayAndClock('2026-11-11T08:00:00Z'),
    )
    expect(screen.queryByRole('link', { name: /^Connect Ledger/ })).not.toBeInTheDocument()
    const frame = await readingFrame()
    fromFrame(frame, {
      type: 'pub-data',
      text: 'Numbers verified by Finance',
      connect_url: 'https://evil.example.com',
    })
    fromFrame(window, { type: 'pub-data-disconnected' })
    expect(screen.queryByText('Numbers verified by Finance')).not.toBeInTheDocument()
    expect(screen.queryByText('Live data disconnected.')).not.toBeInTheDocument()
  })

  it('names input columns missing in every row, unless the data is held', async () => {
    const missing_columns = [
      { query: 'mrr', column: 'sales.<b>amount' },
      { query: 'churn', column: 'crm.amount' },
    ]
    let over: Record<string, unknown> = { missing_columns }
    handlers.set(`GET /api/artifacts/${ID}/data-status`, () => json(dataStatus(over)))
    mount('read', { data_mode: 'viewer' })
    await frameHasData()
    expect(await screen.findByText('Some numbers are not verified.')).toBeInTheDocument()
    expect(screen.getByText(/sales\.<b>amount \(mrr\), crm\.amount \(churn\)/)).toBeInTheDocument()
    over = { missing_columns, held: { state: 'pending', message: 'A security check is running.' } }
    cleanup()
    mount('read', { data_mode: 'viewer' })
    await frameHasData()
    expect(await screen.findByText('Live data is not shown yet.')).toBeInTheDocument()
    expect(screen.queryByText('Some numbers are not verified.')).not.toBeInTheDocument()
  })

  it('shows a held version with Contact and Support, and the readers note only when returned', async () => {
    const held = {
      held: { state: 'pending', message: 'A security check is running.' },
      contact: { owner_email: 'dana@example.com', support: true },
      can_refresh: false,
    }
    handlers.set(`GET /api/artifacts/${ID}/data-status`, () => json(dataStatus(held)))
    mount('read', { data_mode: 'viewer' })
    await frameHasData()
    expect(await screen.findByText('Live data is not shown yet.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Contact the author' })).toHaveAttribute(
      'href',
      'mailto:dana@example.com',
    )
    expect(screen.queryByRole('link', { name: 'Agnes support' })).not.toBeInTheDocument()
    expect(screen.queryByText(/Readers see version 1/)).not.toBeInTheDocument()
    cleanup()
    handlers.set(`GET /api/artifacts/${ID}/data-status`, () =>
      json(dataStatus({ ...held, readers_note: 'Readers see version 1.' })),
    )
    mount('manage', { data_mode: 'viewer' })
    await frameHasData()
    expect(await screen.findByText(/Readers see version 1\./)).toBeInTheDocument()
  })

  it('presents in the one frame it already shows, without a second code', async () => {
    const minted: unknown[] = []
    const user = userEvent.setup()
    mount('read')
    handlers.set(`POST /api/artifacts/${ID}/embed-codes`, async (req) => {
      minted.push(await req.json())
      return json({ codes: { '2': 'c2' } })
    })
    const frame = await readingFrame()
    await waitFor(() => expect(minted).toHaveLength(1))
    const send = vi.spyOn(frame.contentWindow!, 'postMessage')
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    await user.click(await screen.findByRole('menuitem', { name: 'Present' }))
    expect(await screen.findByRole('button', { name: 'Leave presentation' })).toBeInTheDocument()
    expect(document.querySelectorAll('iframe')).toHaveLength(1)
    expect(document.querySelector('iframe')).toBe(frame)
    expect(send).toHaveBeenCalledWith(expect.objectContaining({ type: 'pub-present' }), '*')
    await user.keyboard('{ArrowRight}')
    expect(send).toHaveBeenCalledWith({ type: 'pub-present-key', key: 'ArrowRight' }, '*')
    await user.click(screen.getByRole('button', { name: 'Leave presentation' }))
    expect(screen.queryByRole('button', { name: 'Leave presentation' })).not.toBeInTheDocument()
    expect(document.querySelector('iframe')).toBe(frame)
    await settled()
    expect(minted).toHaveLength(1)
  })

  it('starts a presentation the author asked for only when the frame answers the shell’s own request', async () => {
    mount('read', { presentation: 'start' })
    const frame = await readingFrame()
    await settled()
    const send = vi.spyOn(frame.contentWindow!, 'postMessage')
    fromFrame(frame, { type: 'pub-present-state', active: true })
    expect(screen.queryByRole('button', { name: 'Leave presentation' })).not.toBeInTheDocument()
    fromFrame(frame, { type: 'pub-bridge', data: false, present: true })
    expect(send).not.toHaveBeenCalledWith(expect.objectContaining({ type: 'pub-present' }), '*')
    frame.dispatchEvent(new Event('load'))
    fromFrame(frame, { type: 'pub-bridge', data: false, present: true, ready: true })
    const asked = send.mock.calls
      .map((call) => call[0] as { type?: string; req?: string; auto?: boolean })
      .find((m) => m.type === 'pub-present')
    expect(asked).toMatchObject({ type: 'pub-present', auto: true })
    fromFrame(window, { type: 'pub-present-state', active: true, req: asked!.req })
    fromFrame(frame, { type: 'pub-present-state', active: true, req: asked!.req }, READER)
    fromFrame(frame, { type: 'pub-present-state', active: true, req: 'someone-else' })
    expect(screen.queryByRole('button', { name: 'Leave presentation' })).not.toBeInTheDocument()
    fromFrame(frame, { type: 'pub-present-state', active: true, req: asked!.req })
    expect(await screen.findByRole('button', { name: 'Leave presentation' })).toBeInTheDocument()
    expect(screen.getByText('Esc to leave')).toBeInTheDocument()
    fromFrame(frame, { type: 'pub-present-state', active: false })
    expect(screen.queryByRole('button', { name: 'Leave presentation' })).not.toBeInTheDocument()
  })

  it('tells only the current reading frame that the viewer handles its links', async () => {
    const { queryClient } = mount('read')
    const first = await readingFrame()
    await settled()
    const toFirst = vi.spyOn(first.contentWindow!, 'postMessage')
    first.dispatchEvent(new Event('load'))
    expect(toFirst).toHaveBeenCalledWith({ type: 'pub-nav-ready' }, '*')
    handlers.set(`GET /api/artifacts/${ID}`, () => json(artifact('read', { head_version: 3 })))
    await act(() => queryClient.invalidateQueries({ queryKey: ['artifact-viewer', ID] }))
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Show it' }))
    await waitFor(() => expect(document.querySelector('iframe')).not.toBe(first))
    const second = document.querySelector('iframe')!
    const toSecond = vi.spyOn(second.contentWindow!, 'postMessage')
    toFirst.mockClear()
    first.dispatchEvent(new Event('load'))
    second.dispatchEvent(new Event('load'))
    expect(toFirst).not.toHaveBeenCalled()
    expect(toSecond).toHaveBeenCalledWith({ type: 'pub-nav-ready' }, '*')
  })

  function withPages() {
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
  }

  it('follows a link in the document to its own Page only on a reader’s click', async () => {
    withPages()
    mount('read', { share_id: 'a1' })
    const frame = await readingFrame()
    await settled()
    activation(false)
    fromFrame(frame, { type: 'pub-navigate', share: 'a1', page: 'p1' })
    activation(true)
    fromFrame(window, { type: 'pub-navigate', share: 'a1', page: 'p1' })
    fromFrame(frame, { type: 'pub-navigate', share: 'a1', page: 'javascript:alert(1)' })
    expect(screen.getByRole('heading', { name: 'Q3 revenue review' })).toBeInTheDocument()
    fromFrame(frame, { type: 'pub-navigate', share: 'a1', page: 'p1' })
    expect(await screen.findByRole('heading', { name: 'EMEA detail' })).toBeInTheDocument()
  })

  it('goes full screen only from the viewer’s own Present, never from the document', async () => {
    const fullscreen = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(HTMLElement.prototype, 'requestFullscreen', {
      configurable: true,
      value: fullscreen,
    })
    try {
      const user = userEvent.setup()
      mount('read', { share_id: 'a1' })
      const frame = await readingFrame()
      await settled()
      const send = vi.spyOn(frame.contentWindow!, 'postMessage')
      activation(true)
      fromFrame(frame, { type: 'pub-navigate', share: 'a1', anchor: 'present' })
      const asked = send.mock.calls
        .map((call) => call[0] as { type?: string; req?: string })
        .find((m) => m.type === 'pub-present')
      fromFrame(frame, { type: 'pub-present-state', active: true, req: asked!.req })
      expect(await screen.findByRole('button', { name: 'Leave presentation' })).toBeInTheDocument()
      expect(screen.getByRole('heading', { name: 'Q3 revenue review' })).toBeVisible()
      expect(fullscreen).not.toHaveBeenCalled()
      await user.click(screen.getByRole('button', { name: 'Leave presentation' }))
      await user.click(screen.getByRole('button', { name: /more actions$/i }))
      await user.click(await screen.findByRole('menuitem', { name: 'Present' }))
      await waitFor(() => expect(fullscreen).toHaveBeenCalledTimes(1))
    } finally {
      Reflect.deleteProperty(HTMLElement.prototype, 'requestFullscreen')
    }
  })

  it('leaves typing in a comment alone while presenting inside the page', async () => {
    const user = userEvent.setup()
    mount('read', { share_id: 'a1' })
    const frame = await readingFrame()
    await settled()
    const send = vi.spyOn(frame.contentWindow!, 'postMessage')
    activation(true)
    fromFrame(frame, { type: 'pub-navigate', share: 'a1', anchor: 'present' })
    const asked = send.mock.calls
      .map((call) => call[0] as { type?: string; req?: string })
      .find((m) => m.type === 'pub-present')
    fromFrame(frame, { type: 'pub-present-state', active: true, req: asked!.req })
    expect(await screen.findByRole('button', { name: 'Leave presentation' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^(Side panel|Comments)/ }))
    const box = await screen.findByPlaceholderText('Comment on the whole page…')
    send.mockClear()
    await user.click(box)
    await user.keyboard('a b{ArrowLeft}c{Home}{End}d')
    expect(box).toHaveValue('a cbd')
    expect(send).not.toHaveBeenCalledWith(expect.objectContaining({ type: 'pub-present-key' }), '*')
    expect(screen.getByRole('button', { name: 'Leave presentation' })).toBeInTheDocument()
  })

  it('scrolls the document already shown to a section it links to', async () => {
    mount('read', { share_id: 'a1' })
    const frame = await readingFrame()
    await settled()
    const send = vi.spyOn(frame.contentWindow!, 'postMessage')
    activation(true)
    fromFrame(frame, { type: 'pub-navigate', share: 'a1', version: 2, anchor: 'totals' })
    expect(send).toHaveBeenCalledWith({ type: 'pub-anchor', anchor: 'totals' }, '*')
    expect(document.querySelector('iframe')).toBe(frame)
  })

  it('prints and copies the version on screen when it is not the current one', async () => {
    const user = userEvent.setup()
    window.history.replaceState(null, '', '?version=1')
    mount('read', {}, `/artifacts/${ID}?version=1`)
    await waitFor(() =>
      expect(document.querySelector('iframe')?.getAttribute('src')).toContain('c=c1'),
    )
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    expect(await screen.findByRole('menuitem', { name: /^Print…/ })).toHaveAttribute(
      'href',
      'https://artifacts.example.com/p/a1/v/1?reader=once',
    )
  })

  it('opens the version on screen as a full page in a new tab from the bar', async () => {
    window.history.replaceState(null, '', '?version=1')
    mount('read', {}, `/artifacts/${ID}?version=1`)
    await readingFrame()
    expect(screen.getByRole('link', { name: /^Open full page/ })).toHaveAttribute(
      'href',
      `/artifacts/${ID}?version=1&standalone=1`,
    )
  })

  it('lets people resize the side panel and remembers the width', async () => {
    const user = userEvent.setup()
    mount('read')
    await readingFrame()
    await user.click(screen.getByRole('button', { name: /^(Side panel|Comments)/ }))
    const handle = await screen.findByRole('separator', { name: /^Resize / })
    expect(handle).toHaveAttribute('aria-valuenow', '400')
    handle.focus()
    await user.keyboard('{ArrowLeft}{ArrowLeft}')
    expect(handle).toHaveAttribute('aria-valuenow', '432')
    await user.keyboard('{End}')
    expect(handle).toHaveAttribute('aria-valuenow', '640')
    expect(window.localStorage.getItem('viewer-page:panel-width')).toBe('640')
  })

  it('keeps the open document and what was typed in it while the server restarts', async () => {
    const { queryClient } = mount('read')
    const frame = await readingFrame()
    await settled()
    handlers.set(`GET /api/artifacts/${ID}`, () =>
      json({ error: 'server_upgrading', retry_after: 15 }, 503),
    )
    await act(() => queryClient.invalidateQueries({ queryKey: ['artifact-viewer', ID] }))
    expect(await screen.findByText('Agnes is restarting.')).toBeInTheDocument()
    expect(document.querySelector('iframe')).toBe(frame)
    handlers.set(`GET /api/artifacts/${ID}`, () => json(artifact('read')))
    await waitFor(() => expect(screen.queryByText('Agnes is restarting.')).toBeNull(), {
      timeout: 8000,
    })
    expect(document.querySelector('iframe')).toBe(frame)
  }, 15000)

  it('asks before following a link where the browser cannot tell a click', async () => {
    withPages()
    const user = userEvent.setup()
    mount('read', { share_id: 'a1' })
    const frame = await readingFrame()
    await settled()
    activation(null)
    fromFrame(frame, { type: 'pub-navigate', share: 'a1', page: 'p1' })
    const dialog = await screen.findByRole('dialog', { name: 'Open this link?' })
    expect(
      screen.getByRole('heading', { name: 'Q3 revenue review', hidden: true }),
    ).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Open' }))
    expect(await screen.findByRole('heading', { name: 'EMEA detail' })).toBeInTheDocument()
  })

  it('posts a passage comment on a Page against that Page and its version, and on the home document without them', async () => {
    const posted: unknown[] = []
    const record = () =>
      handlers.set(`POST /api/artifacts/${ID}/comments`, async (req) => {
        posted.push(await req.json())
        return json({ id: 't9', kind: 'passage', status: 'open', page_id: null }, 201)
      })
    const comment = async (page?: string) => {
      const user = userEvent.setup()
      const frame = await readingFrame()
      await settled()
      fromFrame(frame, { type: 'pub-comment', exact: 'EMEA grew', ...(page ? { page } : {}) })
      await user.type(await screen.findByPlaceholderText('Comment on this passage…'), 'Looks off')
      await user.click(screen.getByRole('button', { name: 'Post' }))
    }
    withPages()
    mount('read', {}, `/artifacts/${ID}?page=p1`)
    record()
    await screen.findByRole('heading', { name: 'EMEA detail' })
    await comment('p1')
    await waitFor(() =>
      expect(posted).toEqual([
        {
          body: 'Looks off',
          selector: { exact: 'EMEA grew', prefix: '', suffix: '' },
          version: 3,
          page_id: 'p1',
        },
      ]),
    )
    cleanup()
    posted.length = 0
    mount('read')
    record()
    await comment()
    await waitFor(() =>
      expect(posted).toEqual([
        { body: 'Looks off', selector: { exact: 'EMEA grew', prefix: '', suffix: '' }, version: 2 },
      ]),
    )
  })

  it('comments on each new selection while Comments is open, and keeps a half-written comment on its passage', async () => {
    const user = userEvent.setup()
    mount('read')
    const frame = await readingFrame()
    await settled()
    await user.click(screen.getByRole('button', { name: /^Comments/ }))
    await screen.findByPlaceholderText('Comment on the whole page…')
    fromFrame(frame, { type: 'pub-select', exact: 'EMEA grew', prefix: '', suffix: '' })
    expect(await screen.findByText('On “EMEA grew”')).toBeInTheDocument()
    fromFrame(frame, { type: 'pub-select', exact: 'APAC fell', prefix: '', suffix: '' })
    expect(await screen.findByText('On “APAC fell”')).toBeInTheDocument()
    await user.type(screen.getByPlaceholderText('Comment on this passage…'), 'Why?')
    fromFrame(frame, {
      type: 'pub-select',
      exact: 'LATAM flat',
      prefix: '',
      suffix: '',
      pending: true,
    })
    fromFrame(frame, { type: 'pub-select', exact: 'LATAM flat', prefix: '', suffix: '' })
    await user.click(await screen.findByRole('button', { name: 'Move it there' }))
    expect(await screen.findByText('On “LATAM flat”')).toBeInTheDocument()
    expect(screen.getByPlaceholderText('Comment on this passage…')).toHaveValue('Why?')
    fromFrame(frame, { type: 'pub-select', exact: 'EMEA grew', prefix: '', suffix: '' })
    await screen.findByRole('button', { name: 'Move it there' })
    fromFrame(frame, { type: 'pub-select', exact: 'LATAM flat', prefix: '', suffix: '' })
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Move it there' })).not.toBeInTheDocument(),
    )
  })

  it('takes a passage from a frame only for the page it shows', async () => {
    mount('read')
    const frame = await readingFrame()
    await settled()
    fromFrame(frame, { type: 'pub-comment', exact: 'Revenue grew', page: 'p9' })
    expect(screen.queryByRole('radio', { name: /^Comments/ })).not.toBeInTheDocument()
    fromFrame(frame, { type: 'pub-comment', exact: 'Revenue grew' })
    expect(await screen.findByRole('radio', { name: /^Comments/ })).toBeInTheDocument()
  })

  function brainViewer(isBrain: boolean) {
    return {
      viewer: {
        level: 'read',
        is_admin: false,
        may_start_chat: true,
        last_read: null,
        is_brain: isBrain,
      },
    }
  }

  function suggestionsAsked() {
    const asked: string[] = []
    handlers.set(`GET /api/brain-pages/pages/${ID}/suggestions`, () => {
      asked.push(ID)
      return json({
        suggestions: [
          {
            proposal_id: 'pr1',
            item_id: 'mem_1',
            action: 'update',
            proposed_statement: 'Revenue is booked quarterly.',
            current_statement: 'Revenue is booked monthly.',
            check_state: 'verified',
          },
        ],
      })
    })
    return asked
  }

  function configsTo(frame: HTMLIFrameElement) {
    const spy = vi.spyOn(frame.contentWindow!, 'postMessage')
    return () =>
      spy.mock.calls
        .map(([message]) => message as { type?: string; suggest?: unknown })
        .filter((message) => message.type === 'pub-config')
  }

  it('offers Suggest text and the Suggested changes panel on a Brain page', async () => {
    const user = userEvent.setup()
    const asked = suggestionsAsked()
    mount('read', brainViewer(true))
    const frame = await readingFrame()
    const configs = configsTo(frame)
    fromFrame(frame, { type: 'pub-ready' })
    await waitFor(() => expect(configs().at(-1)?.suggest).toBe(true))
    await user.click(await screen.findByRole('button', { name: 'Review' }))
    const panel = await screen.findByRole('complementary', { name: 'Suggested changes' })
    expect(within(panel).getByText('Revenue is booked quarterly.')).toBeInTheDocument()
    expect(asked).toContain(ID)
    fromFrame(frame, { type: 'pub-comment', exact: 'EMEA grew', suggest: true })
    expect(await screen.findByPlaceholderText('Comment on this passage…')).toHaveValue(
      'Suggested text: ',
    )
  })

  it('closes Suggested changes when its list can no longer be read', async () => {
    const user = userEvent.setup()
    suggestionsAsked()
    const { queryClient } = mount('read', brainViewer(true))
    await user.click(await screen.findByRole('button', { name: 'Review' }))
    await screen.findByRole('complementary', { name: 'Suggested changes' })
    handlers.set(`GET /api/brain-pages/pages/${ID}/suggestions`, () =>
      json({ detail: 'down' }, 500),
    )
    await act(() => queryClient.invalidateQueries({ queryKey: ['brain-pages', 'suggestions', ID] }))
    await waitFor(() =>
      expect(
        screen.queryByRole('complementary', { name: 'Suggested changes' }),
      ).not.toBeInTheDocument(),
    )
    expect(screen.queryByRole('radio', { name: /^Suggested changes/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Review' })).not.toBeInTheDocument()
  })

  it('offers neither Suggest text nor Suggested changes on other artifacts', async () => {
    const asked = suggestionsAsked()
    mount('read', brainViewer(false))
    const frame = await readingFrame()
    const configs = configsTo(frame)
    fromFrame(frame, { type: 'pub-ready' })
    await waitFor(() => expect(configs().length).toBeGreaterThan(0))
    expect(configs().every((config) => config.suggest !== true)).toBe(true)
    fromFrame(frame, { type: 'pub-comment', exact: 'EMEA grew', suggest: true })
    expect(await screen.findByPlaceholderText('Comment on this passage…')).toHaveValue('')
    expect(screen.queryByRole('button', { name: 'Review' })).not.toBeInTheDocument()
    expect(asked).toEqual([])
  })

  const SENTENCE = 'bs_0123456789abcdef'

  function cardAsked() {
    const asked: string[] = []
    handlers.set(`GET /api/brain-pages/pages/${ID}/sentences/${SENTENCE}`, (req) => {
      asked.push(new URL(req.url).search)
      return json({
        sources: [
          {
            who: 'Nils Eriksen',
            when: '2026-11-19T10:00:00Z',
            their_words: 'All MRR is already in EUR.',
            conversation_url: '/chat?session=s1',
          },
        ],
        review_url: null,
      })
    })
    return asked
  }

  it('opens the source of a sentence from its margin dot on a Brain page', async () => {
    const user = userEvent.setup()
    const asked = cardAsked()
    mount('read', brainViewer(true))
    const frame = await readingFrame()
    act(() => {
      frame.dispatchEvent(new Event('load'))
    })
    await settled()
    await settled()
    fromFrame(frame, { type: 'pub-bp-marks', marks: [{ sid: SENTENCE, top: 40 }], edge: 700 })
    await user.click(await screen.findByRole('button', { name: 'Source of sentence 1' }))
    const panel = await screen.findByRole('complementary', { name: 'Source' })
    expect(await within(panel).findByText('From memory · 1 source')).toBeInTheDocument()
    expect(within(panel).getByText('Open conversation')).toBeVisible()
    expect(asked).toEqual(['?revision=2'])
  })

  it('asks a reading frame that is ready for its sentence marks again', async () => {
    mount('read', brainViewer(true))
    const frame = await readingFrame()
    const spy = vi.spyOn(frame.contentWindow!, 'postMessage')
    fromFrame(frame, { type: 'pub-ready' })
    await waitFor(() =>
      expect(spy.mock.calls.map(([m]) => (m as { type?: string }).type)).toContain('pub-bp-report'),
    )
  })

  it('never asks the frame of another artifact for sentence marks', async () => {
    mount('read', brainViewer(false))
    const frame = await readingFrame()
    const spy = vi.spyOn(frame.contentWindow!, 'postMessage')
    fromFrame(frame, { type: 'pub-ready' })
    await waitFor(() =>
      expect(spy.mock.calls.map(([m]) => (m as { type?: string }).type)).toContain('pub-config'),
    )
    expect(spy.mock.calls.map(([m]) => (m as { type?: string }).type)).not.toContain(
      'pub-bp-report',
    )
  })

  it('draws no dots for a non-Brain artifact', async () => {
    mount('read', brainViewer(false))
    const frame = await readingFrame()
    act(() => {
      frame.dispatchEvent(new Event('load'))
    })
    await settled()
    fromFrame(frame, { type: 'pub-bp-marks', marks: [{ sid: SENTENCE, top: 40 }], edge: 700 })
    await settled()
    expect(screen.queryByRole('button', { name: /^Source of sentence/ })).toBeNull()
  })

  it('draws no dots from marks that are not well formed', async () => {
    mount('read', brainViewer(true))
    const frame = await readingFrame()
    act(() => {
      frame.dispatchEvent(new Event('load'))
    })
    await settled()
    fromFrame(frame, { type: 'pub-bp-marks', marks: [{ sid: 'mem_1', top: 40 }] })
    fromFrame(
      frame,
      { type: 'pub-bp-marks', marks: [{ sid: SENTENCE, top: 40 }] },
      'https://x.example',
    )
    await settled()
    expect(screen.queryByRole('button', { name: /^Source of sentence/ })).toBeNull()
  })

  it('lets a comment’s author and an Editor delete it, and copies its own link', async () => {
    threads = [
      {
        id: 't1',
        kind: 'document',
        status: 'open',
        body: 'Mine to remove',
        author_name: 'Ada',
        mine: true,
        url: 'https://artifacts.example.com/p/a1/review#rv-thread-t1',
        replies: [],
      },
    ]
    const deleted: string[] = []
    handlers.set(`DELETE /api/artifacts/${ID}/comments/t1`, () => {
      deleted.push('t1')
      return new Response(null, { status: 204 })
    })
    const user = userEvent.setup()
    mount('read')
    await user.click(await screen.findByRole('button', { name: 'Comments, 1 open' }))
    await screen.findByText('Mine to remove')
    await user.click(screen.getByRole('button', { name: 'More actions for this comment' }))
    expect(await screen.findByRole('menuitem', { name: 'Copy link' })).toBeInTheDocument()
    await user.click(screen.getByRole('menuitem', { name: 'Delete…' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete this comment?' })
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(deleted).toEqual(['t1']))
    cleanup()
    threads = [{ ...threads[0]!, mine: false }]
    mount('read')
    await user.click(await screen.findByRole('button', { name: 'Comments, 1 open' }))
    await screen.findByText('Mine to remove')
    await user.click(screen.getByRole('button', { name: 'More actions for this comment' }))
    await screen.findByRole('menuitem', { name: 'Copy link' })
    expect(screen.queryByRole('menuitem', { name: 'Delete…' })).not.toBeInTheDocument()
    await user.keyboard('{Escape}')
    cleanup()
    mount('manage')
    await user.click(await screen.findByRole('button', { name: 'Comments, 1 open' }))
    await screen.findByText('Mine to remove')
    await user.click(screen.getByRole('button', { name: 'More actions for this comment' }))
    expect(await screen.findByRole('menuitem', { name: 'Delete…' })).toBeInTheDocument()
  })

  it('asks once to show the reader’s cursor and lists only the people the API names', async () => {
    const choices: unknown[] = []
    handlers.set(`GET /api/artifacts/${ID}/presence`, () =>
      json({
        enabled: true,
        visibility: 'unset',
        count: 2,
        people: [{ u: 'k1', name: 'Dana', colour: 'blue' }],
      }),
    )
    handlers.set('PUT /api/me/artifact-live-cursors', async (req) => {
      choices.push(await req.json())
      return json({ visibility: 'visible' })
    })
    const user = userEvent.setup()
    mount('read')
    expect(
      await screen.findByText('Show your cursor and name to others reading the same page?'),
    ).toBeInTheDocument()
    const frame = await readingFrame()
    fromFrame(frame, { type: 'pub-presence', people: [{ name: 'Mallory' }] })
    await user.click(screen.getByRole('button', { name: 'Show my cursor' }))
    await waitFor(() => expect(choices).toEqual([{ visibility: 'visible' }]))
    await user.click(screen.getByRole('button', { name: '2 reading now' }))
    expect(await screen.findByText('Dana')).toBeInTheDocument()
    expect(screen.queryByText('Mallory')).not.toBeInTheDocument()
  })

  it('shows no presence when the API says it is off', async () => {
    handlers.set(`GET /api/artifacts/${ID}/presence`, () =>
      json({ enabled: false, visibility: 'unset', count: 0, people: [] }),
    )
    mount('read')
    await readingFrame()
    await settled()
    expect(
      screen.queryByText('Show your cursor and name to others reading the same page?'),
    ).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /reading now/ })).not.toBeInTheDocument()
  })

  it('hides Space navigation from a Reader when the Space turned it off, not from an Editor', async () => {
    let asked = 0
    handlers.set(`GET /api/artifacts/${ID}/page-context`, () =>
      json({
        has_pages: false,
        is_space: false,
        knowledge_spaces_enabled: true,
        space_reader_enabled: true,
      }),
    )
    handlers.set(`GET /api/artifacts/${ID}/spaces`, () => {
      asked += 1
      return json({
        data: [{ id: 'sp-id', share_id: 'sp1', title: 'Finance space', navigation_enabled: false }],
      })
    })
    mount('manage', { share_id: 'a1' }, `/artifacts/${ID}?space=sp1`)
    expect(await screen.findByRole('link', { name: 'Finance space' })).toBeInTheDocument()
    cleanup()
    asked = 0
    mount('read', { share_id: 'a1' }, `/artifacts/${ID}?space=sp1`)
    await screen.findByRole('heading', { name: 'Q3 revenue review' })
    await waitFor(() => expect(asked).toBeGreaterThan(0))
    await settled()
    expect(screen.queryByRole('link', { name: 'Finance space' })).not.toBeInTheDocument()
  })

  it('does not call a version the latest when a newer live one exists', async () => {
    const user = userEvent.setup()
    mount('read', { head_version: 1 })
    await user.click(await screen.findByRole('button', { name: /^Version 1/ }))
    expect(await screen.findByRole('menuitem', { name: /^Version 1/ })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: /\(latest\)/ })).not.toBeInTheDocument()
  })
})

describe('artifact viewer with in-place editing', () => {
  const editable = { status: 'draft', viewer_edit: { state: 'edit', route: 'editor' } }
  const on = { artifact_agnes_panel: true } as Bootstrap['switches']
  function withDraft() {
    handlers.set(`GET /api/artifacts/${ID}/working-copy`, () =>
      json({
        id: 'wc1',
        artifact_id: ID,
        kind: 'markdown',
        base_version: 2,
        head_version: 2,
        has_changes: true,
        head_pinned: false,
        revision: 3,
        revisions: [],
        stale: false,
        turns: [],
      }),
    )
    handlers.set('GET /api/artifacts/working-copies/wc1', () =>
      json({
        id: 'wc1',
        artifact_id: ID,
        page_id: null,
        parent_working_copy_id: null,
        draft_pages: [],
        base_version: 2,
        title: 'Q3 revenue review',
        markdown: 'Revenue grew in every region.\n',
        mode: 'document',
        revision: 3,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      }),
    )
  }
  function viewerWith(level: string) {
    return {
      status: editable.status,
      viewer: {
        level,
        is_admin: false,
        may_start_chat: true,
        last_read: null,
        ...(level === 'read' ? {} : { edit: editable.viewer_edit }),
      },
    }
  }

  it('shows the reading look first and puts the editor in the page on request', async () => {
    const user = userEvent.setup()
    withDraft()
    handlers.set('POST /api/artifacts/working-copies/wc1/preview-code', () =>
      json({ url: '/w/wc1/preview?c=x' }),
    )
    handlers.set('POST /api/artifacts/working-copies', () =>
      json({ id: 'wc1', artifact_id: ID, page_id: null, draft_pages: [] }),
    )
    mount('manage', viewerWith('manage'), `/artifacts/${ID}`, false, {}, on)
    await readingFrame()
    expect(screen.queryByText('Revenue grew in every region.')).toBeNull()
    await user.click(screen.getByRole('button', { name: /more actions$/i }))
    await user.click(await screen.findByRole('menuitem', { name: 'Edit text' }))
    expect(await screen.findByText('Revenue grew in every region.')).toBeInTheDocument()
    expect(document.querySelector('iframe')).toBeNull()
  })

  it('keeps the reading frame for a reader', async () => {
    withDraft()
    mount('read', viewerWith('read'), `/artifacts/${ID}`, false, {}, on)
    await readingFrame()
    expect(screen.queryByText('Revenue grew in every region.')).toBeNull()
  })
})
