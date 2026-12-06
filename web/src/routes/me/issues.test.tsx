import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import {
  dragOn,
  dropOn,
  pasteInto,
  placeCaretAtEnd,
  typeComment,
} from '../../features/issues/commentEditorTesting'
import { createAppRouter } from '../../router'
import { toastShown } from '../../test-toasts'

const PILOT = '/me/issues'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; query: URLSearchParams }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function readBlob(blob: Blob): Promise<ArrayBuffer> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as ArrayBuffer)
    reader.onerror = () => reject(reader.error)
    reader.readAsArrayBuffer(blob)
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  window.AgnesIssueReport = { open: vi.fn() }
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const target = typeof input === 'string' ? new URL(input, 'http://localhost').href : input
    const body = init?.body instanceof Blob ? await readBlob(init.body) : init?.body
    const req = new Request(target, init ? { ...init, body, signal: undefined } : init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname, query: url.searchParams })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  delete window.AgnesIssueReport
})

const OPEN_ONE = {
  id: 'i1',
  number: 42,
  title: 'Export button does nothing',
  status: 'open',
  created_by: 'u1',
  created_by_email: 'ada@example.com',
  external_key: null,
  external_category: null,
  external_error: null,
  last_activity_at: '2026-09-20T10:00:00Z',
  created_at: '2026-09-20T09:00:00Z',
}
const RESOLVED_ONE = {
  ...OPEN_ONE,
  id: 'i2',
  number: 43,
  title: 'Dashboard is slow',
  status: 'resolved',
  external_key: 'TRACK-9',
  external_category: 'performance',
}

const COMMENT = {
  id: 'c1',
  issue_id: 'i1',
  author_id: 's1',
  author_email: 'support@example.com',
  author_display_name: 'Support desk',
  author_kind: 'support',
  body: 'Can you share the table name?',
  created_at: '2026-09-20T11:00:00Z',
  uploads: [],
  removed_attachments: [],
  unavailable_attachments: [],
  pending_attachments: [],
}

const DETAIL = {
  ...OPEN_ONE,
  kind: 'bug',
  body: 'Clicking Export shows a spinner forever.',
  source_surface: 'web',
  page_url: 'https://agnes.example.com/catalog',
  context_json: { app_version: '1.2.3' },
  comment_count: 1,
  comments: [COMMENT],
  max_upload_bytes: 50_000_000,
}

const DETAIL_HANDLERS: Record<string, Handler> = {
  'GET /api/issues/i1': () => json(DETAIL),
}

const STATUS_FACETS = {
  status: [
    { value: 'open', count: 1 },
    { value: 'awaiting_customer', count: 1 },
    { value: 'resolved', count: 1 },
  ],
  category: [{ value: 'performance', count: 1 }],
}

const byDefault = (c: { query: URLSearchParams }) => c.query.getAll('status').join() === 'active'

function mount(overrides: Record<string, Handler> = {}, entry = PILOT) {
  handlers.set('GET /api/issues/mine', (req) => {
    const statuses = new URL(req.url).searchParams.getAll('status')
    const data = [
      ...(statuses.length === 0 || statuses.includes('open') || statuses.includes('active')
        ? [OPEN_ONE]
        : []),
      ...(statuses.length === 0 || statuses.includes('resolved') ? [RESOLVED_ONE] : []),
    ]
    return json({ data, count: data.length, categorizes: true, facets: STATUS_FACETS })
  })
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

function rowOf(text: string) {
  return screen.getByText(text).closest('tr') as HTMLElement
}

async function pickFilter(group: string, value: string) {
  await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
  const menu = await screen.findByRole('menu', { name: 'Filter reports' })
  const category = within(menu).getByRole('button', { name: new RegExp(`^${group}`) })
  if (category.getAttribute('aria-expanded') !== 'true') await userEvent.click(category)
  const name = new RegExp(`^${value}`)
  const option = await waitFor(
    () =>
      within(menu).queryByRole('radio', { name }) ?? within(menu).getByRole('checkbox', { name }),
  )
  await userEvent.click(option)
  await userEvent.keyboard('{Escape}')
}

async function onlyStatus(value: string) {
  await userEvent.click(screen.getByRole('button', { name: 'Clear Status filter' }))
  await pickFilter('Status', value)
}

describe('MyIssuesPage', () => {
  it('loads the open reports by default and renders one row per report', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(
      screen.getByRole('button', { name: /^Edit filter — Status: Open, Waiting for your reply/ }),
    ).toBeInTheDocument()
    expect(screen.getByText('#42')).toBeInTheDocument()
    expect(
      calls.some((c) => c.method === 'GET' && c.path === '/api/issues/mine' && byDefault(c)),
    ).toBe(true)
  })

  it('never shows a Reporter column', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(screen.queryByRole('columnheader', { name: 'Reporter' })).toBeNull()
    expect(screen.queryByText('ada@example.com')).toBeNull()
  })

  it('filters by status and refetches', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    await onlyStatus('Resolved')
    await waitFor(() => expect(screen.queryByText('Export button does nothing')).toBeNull())
    expect(screen.getByText('Dashboard is slow')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Edit filter — Status: Resolved/ })).toBeVisible()
    expect(
      calls
        .filter((c) => c.path === '/api/issues/mine')
        .at(-1)!
        .query.getAll('status'),
    ).toEqual(['resolved'])
  })

  it('links the title to its own ?report= deep link', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    const link = within(rowOf('Export button does nothing')).getByRole('link', {
      name: 'Export button does nothing',
    })
    expect(link).toHaveAttribute('href', '/me/issues?report=i1')
  })

  it('links each report by its row id even when tracker keys collide', async () => {
    mount({
      'GET /api/issues/mine': () =>
        json({
          data: [
            { ...RESOLVED_ONE, id: 'i2', title: 'First' },
            { ...RESOLVED_ONE, id: 'i3', number: 44, title: 'Second' },
          ],
          count: 2,
        }),
    })
    await screen.findByText('First')
    expect(within(rowOf('First')).getByRole('link', { name: 'First' })).toHaveAttribute(
      'href',
      '/me/issues?report=i2',
    )
    expect(within(rowOf('Second')).getByRole('link', { name: 'Second' })).toHaveAttribute(
      'href',
      '/me/issues?report=i3',
    )
  })

  it('keeps the Category column on every tab when the instance categorizes', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(screen.getByRole('columnheader', { name: 'Category' })).toBeInTheDocument()
    await onlyStatus('Resolved')
    await waitFor(() => expect(screen.queryByText('Export button does nothing')).toBeNull())
    expect(screen.getByRole('columnheader', { name: 'Category' })).toBeInTheDocument()
  })

  it('hides the Category column when the instance does not categorize', async () => {
    mount({
      'GET /api/issues/mine': () => json({ data: [RESOLVED_ONE], count: 1, categorizes: false }),
    })
    await screen.findByText('Dashboard is slow')
    expect(screen.queryByRole('columnheader', { name: 'Category' })).not.toBeInTheDocument()
  })

  it('refetches the list after the report dialog files a report', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    const before = calls.filter(byDefault).length
    window.dispatchEvent(new CustomEvent('agnes:issue-reported', { detail: { id: 'i9' } }))
    await waitFor(() => expect(calls.filter(byDefault).length).toBeGreaterThan(before))
  })

  it('tells the reporter a waiting report is waiting for them', async () => {
    mount({
      'GET /api/issues/mine': () =>
        json({ data: [{ ...OPEN_ONE, status: 'awaiting_customer' }], count: 1, categorizes: true }),
    })
    await screen.findByText('Export button does nothing')
    const row = rowOf('Export button does nothing')
    expect(within(row).getByText('Waiting for your reply')).toBeInTheDocument()
    expect(within(row).queryByText('Waiting on reporter')).toBeNull()
  })

  it('hides the delivery-failure badge from the reporter', async () => {
    mount({
      'GET /api/issues/mine': () =>
        json({
          data: [{ ...OPEN_ONE, external_error: 'tracker rejected the payload' }],
          count: 1,
          categorizes: true,
        }),
    })
    await screen.findByText('Export button does nothing')
    expect(screen.queryByText('Parked')).toBeNull()
    expect(screen.queryByTitle('tracker rejected the payload')).toBeNull()
  })

  it('polls the list while the page stays open', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      mount()
      await screen.findByText('Export button does nothing')
      const before = calls.filter(byDefault).length
      await vi.advanceTimersByTimeAsync(30_000)
      await waitFor(() => expect(calls.filter(byDefault).length).toBeGreaterThan(before))
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows the empty-tab message matching the Jinja copy', async () => {
    mount({ 'GET /api/issues/mine': () => json({ data: [], count: 0 }) })
    await screen.findByText('You haven’t reported anything yet.')
    expect(screen.getByText('Report a problem', { selector: 'strong' })).toBeInTheDocument()
    expect(screen.getByText(/or in the Help menu, to file one/)).toBeInTheDocument()
  })

  it('opens the report dialog from the primary action', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    await userEvent.click(screen.getByRole('button', { name: 'Report a problem' }))
    expect(window.AgnesIssueReport?.open).toHaveBeenCalled()
  })

  it('opens the report in a side panel when the row is clicked', async () => {
    mount(DETAIL_HANDLERS)
    await screen.findByText('Export button does nothing')
    await userEvent.click(within(rowOf('Export button does nothing')).getByText('#42'))
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    expect(within(panel).getByText('#42 Export button does nothing')).toBeInTheDocument()
    expect(within(panel).getByText('Can you share the table name?')).toBeInTheDocument()
    expect(within(panel).getByText('Support')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'GET' && c.path === '/api/issues/i1')).toBe(true)
  })

  it('opens the panel on a plain title click instead of navigating away', async () => {
    mount(DETAIL_HANDLERS)
    await screen.findByText('Export button does nothing')
    await userEvent.click(
      within(rowOf('Export button does nothing')).getByRole('link', {
        name: 'Export button does nothing',
      }),
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
  })

  it('opens the panel straight from a ?report= deep link', async () => {
    mount(DETAIL_HANDLERS, PILOT + '?report=i1')
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
  })

  it('blocks Post comment while the draft is over the character limit', async () => {
    mount(DETAIL_HANDLERS, PILOT + '?report=i1')
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    typeComment(await within(panel).findByLabelText('Add a comment'), 'x'.repeat(8001))
    await waitFor(() =>
      expect(within(panel).getByRole('button', { name: 'Post comment' })).toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    expect(within(panel).getByText('8001 / 8000')).toBeInTheDocument()
  })

  it('posts a comment and refreshes the thread', async () => {
    let posted: unknown = null
    mount({
      ...DETAIL_HANDLERS,
      'POST /api/issues/i1/comments': async (req) => {
        posted = await req.json()
        return json({ ...COMMENT, id: 'c2', body: 'It is the orders table.' }, 201)
      },
    })
    await screen.findByText('Export button does nothing')
    await userEvent.click(within(rowOf('Export button does nothing')).getByText('#42'))
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    const before = calls.filter((c) => c.path === '/api/issues/i1').length
    typeComment(await within(panel).findByLabelText('Add a comment'), 'It is the orders table.')
    await userEvent.click(within(panel).getByRole('button', { name: 'Post comment' }))
    await waitFor(() =>
      expect(calls.filter((c) => c.path === '/api/issues/i1').length).toBeGreaterThan(before),
    )
    expect(posted).toEqual({ body: 'It is the orders table.', attachment_count: 0 })
    await waitFor(() => expect(within(panel).getByLabelText('Add a comment').textContent).toBe(''))
  })

  it('reports a load failure through the shared toast', async () => {
    const view = mount({ 'GET /api/issues/mine': () => json({ detail: 'boom' }, 500) })
    await within(view.container).findByText(/Failed to load/)
    await toastShown(
      'Failed to load: Something went wrong on the server. Reload the page and try again.',
      'error',
    )
  })
})

const CLOSED = 'This report is closed. If you still need help, report a new problem.'
const REFUSED = { detail: { error: 'replies_closed', message: CLOSED } }

function mountClosed(closed: boolean) {
  mount(
    {
      'GET /api/issues/i1': () =>
        json({ ...DETAIL, external_replies_closed: closed, replies_open: !closed }),
    },
    PILOT + '?report=i1',
  )
}

describe('MyIssuesPage closed report', () => {
  it('replaces the reply box with a button that closes the panel and opens Report a problem', async () => {
    mountClosed(true)
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    expect(within(panel).queryByLabelText('Add a comment')).toBeNull()
    expect(within(panel).queryByRole('button', { name: 'Post comment' })).toBeNull()
    expect(document.getElementById('iss-attach-input')).toBeNull()
    expect(within(panel).getByText('Replies closed')).toBeInTheDocument()
    expect(within(panel).getByText(CLOSED)).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'Report a new problem' }))
    expect(window.AgnesIssueReport?.open).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('keeps the sentence without a dead button when the dialog is absent', async () => {
    delete window.AgnesIssueReport
    mountClosed(true)
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText(CLOSED)
    expect(within(panel).queryByRole('button', { name: /report a new problem/i })).toBeNull()
    expect(within(panel).queryByRole('link', { name: /report a new problem/i })).toBeNull()
  })

  it('keeps the reply box on a report whose replies are open', async () => {
    mountClosed(false)
    const panel = await screen.findByRole('dialog')
    expect(await within(panel).findByLabelText('Add a comment')).toBeInTheDocument()
    expect(within(panel).queryByText(/This report is closed/)).toBeNull()
    expect(within(panel).queryByText('Replies closed')).toBeNull()
  })

  it('swaps the form for the notice and toasts the message when a comment is refused', async () => {
    let closed = false
    mount(
      {
        'GET /api/issues/i1': () =>
          json({ ...DETAIL, external_replies_closed: closed, replies_open: !closed }),
        'POST /api/issues/i1/comments': () => {
          closed = true
          return json(REFUSED, 409)
        },
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    typeComment(await within(panel).findByLabelText('Add a comment'), 'Still broken')
    await userEvent.upload(
      document.getElementById('iss-attach-input') as HTMLInputElement,
      new File(['d'], 'draft.txt', { type: 'text/plain' }),
    )
    await userEvent.click(within(panel).getByRole('button', { name: 'Post comment' }))
    await within(panel).findByRole('button', { name: 'Report a new problem' })
    expect(within(panel).queryByLabelText('Add a comment')).toBeNull()
    await toastShown('Comment failed: ' + CLOSED, 'error')
    expect(within(panel).queryByText('draft.txt')).toBeNull()
  })

  it('keeps a file refused as closed on screen with the reason and shows the notice', async () => {
    let closed = false
    mount(
      {
        'GET /api/issues/i1': () =>
          json({ ...DETAIL, external_replies_closed: closed, replies_open: !closed }),
        'POST /api/issues/i1/comments': () => json({ ...COMMENT, id: 'c2' }, 201),
        'POST /api/issues/i1/comments/c2/uploads': () => {
          closed = true
          return json(REFUSED, 409)
        },
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByLabelText('Add a comment')
    await userEvent.upload(
      document.getElementById('iss-attach-input') as HTMLInputElement,
      new File(['a'], 'a.txt', { type: 'text/plain' }),
    )
    await userEvent.click(within(panel).getByRole('button', { name: 'Post comment' }))
    await within(panel).findByRole('button', { name: 'Report a new problem' })
    expect(within(panel).getByText('a.txt')).toBeInTheDocument()
    expect(within(panel).getAllByText(CLOSED).length).toBeGreaterThan(0)
    expect(within(panel).queryByRole('button', { name: 'Retry a.txt' })).toBeNull()
  })
})

describe('MyIssuesPage follow-up ticket', () => {
  it('keeps the reply box on a closed ticket that takes replies and names the ticket it follows', async () => {
    mount(
      {
        'GET /api/issues/i1': () =>
          json({
            ...DETAIL,
            external_key: 'EXT-42',
            external_key_history: ['EXT-9'],
            external_replies_closed: true,
            replies_open: true,
          }),
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    expect(await within(panel).findByLabelText('Add a comment')).toBeInTheDocument()
    expect(within(panel).queryByText('Replies closed')).toBeNull()
    expect(within(panel).queryByText(/This report is closed/)).toBeNull()
    expect(screen.getByText('#42 · EXT-42 Export button does nothing')).toBeInTheDocument()
    expect(screen.getByText(/^follows EXT-9 · Reported/)).toBeInTheDocument()
  })
})

describe('MyIssuesPage attachments', () => {
  const COMMENT_FILE = {
    id: 'up1',
    comment_id: 'c1',
    filename: 'trace.log',
    media_type: 'text/plain',
    size_bytes: 12,
    deletable: true,
    removed: false,
  }

  async function openPanel(overrides: Record<string, Handler> = {}) {
    mount({ ...DETAIL_HANDLERS, ...overrides })
    await screen.findByText('Export button does nothing')
    await userEvent.click(within(rowOf('Export button does nothing')).getByText('#42'))
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    return panel
  }

  function picker() {
    return document.getElementById('iss-attach-input') as HTMLInputElement
  }

  function postsAndUploads() {
    return calls.filter((c) => c.method === 'POST').map((c) => c.path + c.query.toString())
  }

  it('posts a file-only comment with its attachment count and uploads the raw body', async () => {
    let posted: unknown = null
    let uploadBody = ''
    let uploadType: string | null = null
    const panel = await openPanel({
      'POST /api/issues/i1/comments': async (req) => {
        posted = await req.json()
        return json({ ...COMMENT, id: 'c2', body: '' }, 201)
      },
      'POST /api/issues/i1/comments/c2/uploads': async (req) => {
        uploadType = req.headers.get('content-type')
        uploadBody = await req.text()
        return json({}, 201)
      },
    })
    await userEvent.upload(picker(), new File(['hello'], 'notes file.txt', { type: 'text/plain' }))
    await within(panel).findByText('notes file.txt')
    await userEvent.click(within(panel).getByRole('button', { name: 'Post comment' }))
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/issues/i1/comments/c2/uploads')).toBe(true),
    )
    expect(posted).toEqual({ body: '', attachment_count: 1 })
    expect(uploadType).toBe('application/octet-stream')
    expect(uploadBody).toBe('hello')
    const upload = calls.find((c) => c.path === '/api/issues/i1/comments/c2/uploads')
    expect(upload?.query.get('filename')).toBe('notes file.txt')
    expect(upload?.query.get('media_type')).toBe('text/plain')
    await waitFor(() => expect(within(panel).queryByText('notes file.txt')).toBeNull())
  })

  it('uploads several files one after another', async () => {
    const panel = await openPanel({
      'POST /api/issues/i1/comments': () => json({ ...COMMENT, id: 'c2' }, 201),
      'POST /api/issues/i1/comments/c2/uploads': () => json({}, 201),
    })
    await userEvent.upload(picker(), [
      new File(['a'], 'a.txt', { type: 'text/plain' }),
      new File(['b'], 'b.txt', { type: 'text/plain' }),
    ])
    await userEvent.click(within(panel).getByRole('button', { name: 'Post comment' }))
    await waitFor(() =>
      expect(
        calls
          .filter((c) => c.path === '/api/issues/i1/comments/c2/uploads')
          .map((c) => c.query.get('filename')),
      ).toEqual(['a.txt', 'b.txt']),
    )
  })

  it('starts the next upload without waiting for the detail refetch', async () => {
    let held = false
    let release: () => void = () => undefined
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    const panel = await openPanel({
      'GET /api/issues/i1': async () => {
        if (held) await gate
        return json(DETAIL)
      },
      'POST /api/issues/i1/comments': () => {
        held = true
        return json({ ...COMMENT, id: 'c2' }, 201)
      },
      'POST /api/issues/i1/comments/c2/uploads': () => json({}, 201),
    })
    await userEvent.upload(picker(), [
      new File(['a'], 'a.txt', { type: 'text/plain' }),
      new File(['b'], 'b.txt', { type: 'text/plain' }),
    ])
    await userEvent.click(within(panel).getByRole('button', { name: 'Post comment' }))
    try {
      await waitFor(() =>
        expect(
          calls
            .filter((c) => c.path === '/api/issues/i1/comments/c2/uploads')
            .map((c) => c.query.get('filename')),
        ).toEqual(['a.txt', 'b.txt']),
      )
    } finally {
      release()
    }
  })

  it('keeps a failed upload on screen and retries it', async () => {
    let attempts = 0
    const panel = await openPanel({
      'POST /api/issues/i1/comments': () => json({ ...COMMENT, id: 'c2' }, 201),
      'POST /api/issues/i1/comments/c2/uploads': () => {
        attempts += 1
        return attempts === 1 ? json({ detail: 'disk full' }, 500) : json({}, 201)
      },
    })
    await userEvent.upload(picker(), new File(['a'], 'a.txt', { type: 'text/plain' }))
    await userEvent.click(within(panel).getByRole('button', { name: 'Post comment' }))
    await within(panel).findByText('disk full')
    await userEvent.click(within(panel).getByRole('button', { name: 'Retry a.txt' }))
    await waitFor(() => expect(attempts).toBe(2))
    await waitFor(() => expect(within(panel).queryByText('a.txt')).toBeNull())
  })

  it('drops an unsent file without posting anything', async () => {
    const panel = await openPanel()
    await userEvent.upload(picker(), new File(['a'], 'a.txt', { type: 'text/plain' }))
    await within(panel).findByText('a.txt')
    expect(within(panel).getByRole('button', { name: 'Post comment' })).toBeEnabled()
    await userEvent.click(within(panel).getByRole('button', { name: 'Remove a.txt' }))
    expect(within(panel).queryByText('a.txt')).toBeNull()
    expect(within(panel).getByRole('button', { name: 'Post comment' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    expect(postsAndUploads()).toEqual([])
  })

  describe('dropped and pasted files', () => {
    const SHOT = () => new File(['png'], 'shot.png', { type: 'image/png' })
    const LOG = () => new File(['line one'], 'trace.log', { type: 'text/plain' })

    async function editorIn(panel: HTMLElement) {
      const box = await within(panel).findByLabelText('Add a comment')
      typeComment(box, 'Half a sentence')
      await within(panel).findByText('15 / 8000')
      return box
    }

    function chipNames() {
      const chips = document.getElementById('iss-attach-chips')
      return chips
        ? within(chips)
            .queryAllByText(/\.(png|log)$/)
            .map((n) => n.textContent)
        : []
    }

    it('attaches an image dropped on the editor and leaves the text alone', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      expect(dropOn(box, { files: [SHOT()] })).toBe(true)
      await within(panel).findByText('shot.png')
      expect(chipNames()).toEqual(['shot.png'])
      expect(box.textContent).toBe('Half a sentence')
      expect(postsAndUploads()).toEqual([])
    })

    it('attaches a text file dropped on the editor instead of inserting its contents', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      dropOn(box, { files: [LOG()] })
      await within(panel).findByText('trace.log')
      expect(chipNames()).toEqual(['trace.log'])
      expect(box.textContent).toBe('Half a sentence')
      expect(within(panel).getByText('15 / 8000')).toBeInTheDocument()
    })

    it('attaches a file dropped anywhere on the reply area', async () => {
      const panel = await openPanel()
      await editorIn(panel)
      dropOn(within(panel).getByRole('button', { name: 'Post comment' }), { files: [LOG()] })
      await within(panel).findByText('trace.log')
      expect(chipNames()).toEqual(['trace.log'])
    })

    it('attaches a file dropped on the drop zone once', async () => {
      const panel = await openPanel()
      const zone = panel.querySelector('[data-slot="file-upload-dropzone"]') as HTMLElement
      dropOn(zone, { files: [LOG()] })
      await within(panel).findByText('trace.log')
      expect(chipNames()).toEqual(['trace.log'])
    })

    it('attaches the files of a drop and skips a folder in it', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      dropOn(box, { files: [LOG()], folders: ['logs'] })
      await within(panel).findByText('trace.log')
      expect(chipNames()).toEqual(['trace.log'])
    })

    it('attaches and inserts nothing for a folder dropped on its own', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      expect(dropOn(box, { folders: ['logs'] })).toBe(true)
      expect(chipNames()).toEqual([])
      expect(box.textContent).toBe('Half a sentence')
    })

    it('leaves a text drop to the editor', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      expect(dropOn(box, { text: 'moved words' })).toBe(false)
      expect(chipNames()).toEqual([])
    })

    it('keeps the browser from opening a file dragged over the reply area', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      expect(dragOn(box, 'dragover', { files: [SHOT()] })).toBe(true)
    })

    it('marks the reply area while a file is dragged over it', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      const form = box.closest('form') as HTMLElement
      const button = within(panel).getByRole('button', { name: 'Post comment' })
      expect(form).not.toHaveAttribute('data-dropping')
      dragOn(box, 'dragenter', { files: [SHOT()] })
      expect(form).toHaveAttribute('data-dropping')
      dragOn(button, 'dragenter', { files: [SHOT()] })
      dragOn(box, 'dragleave', { files: [SHOT()] })
      expect(form).toHaveAttribute('data-dropping')
      dragOn(button, 'dragleave', { files: [SHOT()] })
      expect(form).not.toHaveAttribute('data-dropping')
      dragOn(box, 'dragenter', { files: [SHOT()] })
      dropOn(box, { files: [SHOT()] })
      expect(form).not.toHaveAttribute('data-dropping')
    })

    it('clears the mark when an element the drag entered is removed', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      const form = box.closest('form') as HTMLElement
      dropOn(box, { files: [LOG()] })
      const remove = await within(panel).findByRole('button', { name: 'Remove trace.log' })
      dragOn(box, 'dragenter', { files: [SHOT()] })
      dragOn(remove, 'dragenter', { files: [SHOT()] })
      await userEvent.click(remove)
      expect(within(panel).queryByText('trace.log')).toBeNull()
      dragOn(box, 'dragleave', { files: [SHOT()] })
      expect(form).not.toHaveAttribute('data-dropping')
    })

    it('does not mark the reply area for a text drag', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      dragOn(box, 'dragenter', { text: 'words' })
      expect(box.closest('form')).not.toHaveAttribute('data-dropping')
    })

    it('attaches a pasted screenshot once', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      placeCaretAtEnd(box)
      expect(pasteInto(box, { files: [SHOT()] })).toBe(true)
      await within(panel).findByText('shot.png')
      expect(chipNames()).toEqual(['shot.png'])
      expect(box.textContent).toBe('Half a sentence')
    })

    it('attaches an image copied from a page without inserting its markup', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      placeCaretAtEnd(box)
      pasteInto(box, { files: [SHOT()], html: '<p>shot caption</p>' })
      await within(panel).findByText('shot.png')
      expect(chipNames()).toEqual(['shot.png'])
      expect(box.textContent).toBe('Half a sentence')
    })

    it('attaches a pasted image whose plain text is empty', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      placeCaretAtEnd(box)
      expect(pasteInto(box, { files: [SHOT()], text: '' })).toBe(true)
      await within(panel).findByText('shot.png')
      expect(chipNames()).toEqual(['shot.png'])
      expect(box.textContent).toBe('Half a sentence')
    })

    it('pastes the text of a clipboard that also carries an image of it', async () => {
      const panel = await openPanel()
      const box = await editorIn(panel)
      placeCaretAtEnd(box)
      pasteInto(box, { files: [SHOT()], text: ' cells' })
      await waitFor(() => expect(box.textContent).toBe('Half a sentence cells'))
      expect(chipNames()).toEqual([])
    })

    it('leaves a plain text paste to the editor, which reads it as markdown', async () => {
      let posted: unknown = null
      const panel = await openPanel({
        'POST /api/issues/i1/comments': async (req) => {
          posted = await req.json()
          return json({ ...COMMENT, id: 'c2' }, 201)
        },
      })
      const box = await editorIn(panel)
      placeCaretAtEnd(box)
      pasteInto(box, { text: ' and more' })
      await waitFor(() => expect(box.textContent).toBe('Half a sentence and more'))
      placeCaretAtEnd(box)
      expect(pasteInto(box, { text: '```\nSELECT * FROM t_x\n```' })).toBe(true)
      await waitFor(() => expect(box.textContent).toContain('SELECT * FROM t_x'))
      expect(chipNames()).toEqual([])
      await userEvent.click(within(panel).getByRole('button', { name: 'Post comment' }))
      await waitFor(() =>
        expect(posted).toEqual({
          body: 'Half a sentence and more\n\n```\nSELECT * FROM t_x\n```',
          attachment_count: 0,
        }),
      )
    })
  })

  it('refuses a file over the limit the server reports for this instance', async () => {
    await openPanel({
      'GET /api/issues/i1': () => json({ ...DETAIL, max_upload_bytes: 3_500_000 }),
    })
    const big = new File(['x'], 'trace.zip')
    Object.defineProperty(big, 'size', { value: 3_500_001 })
    await userEvent.upload(picker(), big)
    await toastShown('"trace.zip" is over 3.5 MB, too large to attach.')
  })

  it('accepts a file at the 50 MB cap, past the old 3.5 MB one', async () => {
    const panel = await openPanel()
    const atCap = new File(['x'], 'capture.mp4')
    Object.defineProperty(atCap, 'size', { value: 50_000_000 })
    await userEvent.upload(picker(), atCap)
    expect(await within(panel).findByText('capture.mp4')).toBeTruthy()
  })

  it('refuses empty, oversized and surplus files with a toast', async () => {
    const panel = await openPanel()
    await userEvent.upload(picker(), new File([], 'empty.txt', { type: 'text/plain' }))
    await toastShown(/"empty\.txt" is empty/)
    const big = new File(['x'], 'big.bin')
    Object.defineProperty(big, 'size', { value: 50_000_001 })
    await userEvent.upload(picker(), big)
    await toastShown('"big.bin" is over 50 MB, too large to attach.')
    expect(within(panel).queryByText('empty.txt')).toBeNull()
    expect(within(panel).queryByText('big.bin')).toBeNull()
    await userEvent.upload(
      picker(),
      Array.from(
        { length: 6 },
        (_, i) => new File(['x'], 'f' + i + '.txt', { type: 'text/plain' }),
      ),
    )
    await toastShown(/only 5 files fit on one comment/)
    expect(within(panel).getByText('f4.txt')).toBeInTheDocument()
    expect(within(panel).queryByText('f5.txt')).toBeNull()
  })

  it('shows uploads and the removed marker of a removed upload under a comment', async () => {
    const panel = await openPanel({
      'GET /api/issues/i1': () =>
        json({
          ...DETAIL,
          comments: [
            {
              ...COMMENT,
              uploads: [
                COMMENT_FILE,
                {
                  ...COMMENT_FILE,
                  id: 'up2',
                  filename: 'shot.png',
                  media_type: 'image/png',
                  deletable: false,
                },
                {
                  ...COMMENT_FILE,
                  id: 'up3',
                  filename: 'gone.pdf',
                  removed: true,
                  deletable: false,
                },
              ],
            },
          ],
        }),
    })
    expect(within(panel).getByRole('link', { name: 'trace.log' })).toHaveAttribute(
      'href',
      '/api/issues/i1/uploads/up1',
    )
    expect(within(panel).getByRole('img', { name: 'shot.png' })).toHaveAttribute(
      'src',
      '/api/issues/i1/uploads/up2',
    )
    expect(within(panel).getByText('gone.pdf')).toBeInTheDocument()
    expect(within(panel).getAllByText('Removed by support')).toHaveLength(1)
    expect(within(panel).queryByRole('button', { name: 'Delete shot.png' })).toBeNull()
  })

  describe('removed inbound attachments in a comment body', () => {
    const removed = [{ id: 'att9', filename: 'old.zip' }]

    async function openWith(comments: Array<Record<string, unknown>>) {
      return openPanel({
        'GET /api/issues/i1': () =>
          json({
            ...DETAIL,
            comments: comments.map((c, i) => ({
              ...COMMENT,
              id: 'c' + (i + 1),
              removed_attachments: removed,
              ...c,
            })),
          }),
      })
    }

    it('replaces the link and the image of a removed file only in the comment that has them', async () => {
      const panel = await openWith([
        {
          body: 'See [old.zip](/api/issues/i1/attachments/att9) and ![pic](/api/issues/i1/attachments/att9)',
        },
        { body: 'No files here' },
        { body: 'Still there: [keep.txt](/api/issues/i1/attachments/att1)' },
      ])
      expect(within(panel).queryByRole('link', { name: 'old.zip' })).toBeNull()
      expect(within(panel).queryByRole('img', { name: 'pic' })).toBeNull()
      expect(within(panel).getAllByText('old.zip — Removed by support')).toHaveLength(2)
      expect(within(panel).getByRole('link', { name: 'keep.txt' })).toHaveAttribute(
        'href',
        '/api/issues/i1/attachments/att1',
      )
      expect(within(panel).getByText('No files here')).toBeInTheDocument()
    })

    it("leaves another report's attachment with the same tracker id alone", async () => {
      const panel = await openWith([{ body: '[theirs.zip](/api/issues/other/attachments/att9)' }])
      expect(within(panel).getByRole('link', { name: 'theirs.zip' })).toHaveAttribute(
        'href',
        '/api/issues/other/attachments/att9',
      )
      expect(within(panel).queryByText(/Removed by support/)).toBeNull()
    })

    it('replaces an image whose caption contains brackets', async () => {
      const panel = await openWith([{ body: '![before [edit]](/api/issues/i1/attachments/att9)' }])
      expect(within(panel).queryByRole('img')).toBeNull()
      expect(within(panel).getByText('old.zip — Removed by support')).toBeInTheDocument()
    })

    it('leaves the path inside inline code and a code block untouched', async () => {
      const panel = await openWith([
        {
          body: 'Run `/api/issues/i1/attachments/att9` or\n\n```\n[old.zip](/api/issues/i1/attachments/att9)\n```',
        },
      ])
      expect(within(panel).getByText('/api/issues/i1/attachments/att9')).toBeInTheDocument()
      expect(
        within(panel).getByText('[old.zip](/api/issues/i1/attachments/att9)'),
      ).toBeInTheDocument()
      expect(within(panel).queryByText(/Removed by support/)).toBeNull()
    })
  })

  it('names a support file that will not arrive, and one on its way until it lands', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      let served = 0
      const panel = await openPanel({
        'GET /api/issues/i1': () => {
          served += 1
          return json({
            ...DETAIL,
            comments: [
              {
                ...COMMENT,
                body: '![late.png](/api/issues/i1/attachments/att3) [report.pdf](/api/issues/i1/attachments/att2) ![big.png](/api/issues/i1/attachments/att5)',
                unavailable_attachments: [
                  { id: 'att2', filename: 'report.pdf' },
                  { id: 'att5', filename: 'big.png' },
                ],
                pending_attachments: served > 1 ? [] : [{ id: 'att3', filename: 'late.png' }],
              },
            ],
          })
        },
      })
      expect(within(panel).getByText(/report\.pdf/)).toBeInTheDocument()
      expect(within(panel).getByText(/big\.png/)).toBeInTheDocument()
      expect(within(panel).getByText(/late\.png/)).toBeInTheDocument()
      expect(within(panel).queryByRole('link', { name: 'report.pdf' })).toBeNull()
      expect(within(panel).queryByRole('img')).toBeNull()

      await vi.advanceTimersByTimeAsync(10_000)
      expect(await within(panel).findByRole('img', { name: 'late.png' })).toBeInTheDocument()
      expect(within(panel).queryByText(/late\.png/)).toBeNull()
      expect(within(panel).getByText(/big\.png/)).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('deletes an unsent upload after confirmation and refetches', async () => {
    let deleted = false
    const panel = await openPanel({
      'GET /api/issues/i1': () =>
        json({
          ...DETAIL,
          comments: [{ ...COMMENT, uploads: deleted ? [] : [COMMENT_FILE] }],
        }),
      'DELETE /api/issues/i1/uploads/up1': () => {
        deleted = true
        return new Response(null, { status: 204 })
      },
    })
    await userEvent.click(within(panel).getByRole('button', { name: 'Delete trace.log' }))
    const confirm = await screen.findByText('Delete trace.log?')
    expect(confirm).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(within(panel).queryByText('trace.log')).toBeNull())
    expect(
      calls.some((c) => c.method === 'DELETE' && c.path === '/api/issues/i1/uploads/up1'),
    ).toBe(true)
  })

  it('shows the hint when support already received the upload', async () => {
    const panel = await openPanel({
      'GET /api/issues/i1': () =>
        json({ ...DETAIL, comments: [{ ...COMMENT, uploads: [COMMENT_FILE] }] }),
      'DELETE /api/issues/i1/uploads/up1': () =>
        json(
          {
            detail: {
              error: 'already_sent',
              message: 'Support already has this file.',
              hint: 'Reply to ask them to disregard it.',
            },
          },
          409,
        ),
    })
    await userEvent.click(within(panel).getByRole('button', { name: 'Delete trace.log' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    await toastShown('Support already has this file. Reply to ask them to disregard it.')
  })
})

const THREAD = [
  { ...COMMENT, id: 't1', author_kind: 'reporter', author_display_name: 'Ada', body: 'Mine' },
  { ...COMMENT, id: 't2', author_kind: 'admin', author_display_name: 'Grace', body: 'Ours' },
  { ...COMMENT, id: 't3', author_kind: 'support', author_display_name: 'Desk', body: 'Theirs' },
  { ...COMMENT, id: 't4', author_kind: 'constructor', author_display_name: 'Who', body: 'Odd' },
  {
    ...COMMENT,
    id: 't5',
    author_kind: 'admin',
    author_team: 'Data team',
    author_display_name: 'Lin',
    body: 'Team',
  },
]

function cardOf(panel: HTMLElement, body: string) {
  return within(panel).getByText(body).closest('li') as HTMLElement
}

describe('MyIssuesPage thread', () => {
  it('puts the reporter left and every answer right, tinting only Support', async () => {
    mount(
      { 'GET /api/issues/i1': () => json({ ...DETAIL, comments: THREAD }) },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Mine')
    const mine = cardOf(panel, 'Mine')
    const ours = cardOf(panel, 'Ours')
    const theirs = cardOf(panel, 'Theirs')
    const odd = cardOf(panel, 'Odd')
    expect(mine).toHaveClass('tw:self-start')
    for (const card of [ours, theirs, odd]) {
      expect(card).toHaveClass('tw:self-end')
    }
    expect(theirs.style.boxShadow).toContain('var(--ds-support-line)')
    expect(theirs.style.background).toContain('var(--ds-support-soft)')
    for (const card of [mine, ours, odd]) {
      expect(card.style.boxShadow).toBe('')
    }
    expect(within(mine).getByText('Reporter')).toBeInTheDocument()
    expect(within(ours).getByText('Admin')).toBeInTheDocument()
    expect(within(theirs).getByText('Support')).toBeInTheDocument()
    expect(within(odd).getByText('Other')).toBeInTheDocument()
    const team = cardOf(panel, 'Team')
    expect(team).toHaveClass('tw:self-end')
    expect(within(team).getByText('Data team')).toBeInTheDocument()
    expect(within(team).queryByText('Admin')).not.toBeInTheDocument()
  })

  it('refreshes an open report every 10 s without losing a draft or a pending file', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      let served = 0
      mount(
        {
          'GET /api/issues/i1': () => {
            served += 1
            const reply = { ...COMMENT, id: 'c9', body: 'A new answer from support.' }
            return json({ ...DETAIL, comments: served > 1 ? [COMMENT, reply] : [COMMENT] })
          },
        },
        PILOT + '?report=i1',
      )
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
      const panel = await screen.findByRole('dialog')
      await within(panel).findByText('Clicking Export shows a spinner forever.')
      typeComment(await within(panel).findByLabelText('Add a comment'), 'Half a sentence')
      await user.upload(
        document.getElementById('iss-attach-input') as HTMLInputElement,
        new File(['x'], 'pending.txt', { type: 'text/plain' }),
      )
      await within(panel).findByText('pending.txt')
      await vi.advanceTimersByTimeAsync(10_000)
      await within(panel).findByText('A new answer from support.')
      expect(served).toBeGreaterThan(1)
      expect(within(panel).getByLabelText('Add a comment').textContent).toBe('Half a sentence')
      expect(within(panel).getByText('pending.txt')).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('keeps the last good report on screen when a refresh fails', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      let served = 0
      mount(
        {
          'GET /api/issues/i1': () => {
            served += 1
            return served > 1 ? json({ detail: 'boom' }, 500) : json(DETAIL)
          },
        },
        PILOT + '?report=i1',
      )
      const panel = await screen.findByRole('dialog')
      await within(panel).findByText('Clicking Export shows a spinner forever.')
      await vi.advanceTimersByTimeAsync(10_000)
      await waitFor(() => expect(served).toBeGreaterThan(1))
      expect(
        within(panel).getByText('Clicking Export shows a spinner forever.'),
      ).toBeInTheDocument()
      expect(within(panel).queryByText(/Failed to load/)).toBeNull()
      expect(within(panel).getByLabelText('Add a comment')).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('Assigned to my teams', () => {
  const TRIAGE = {
    state: 'decided',
    version: 3,
    responder: { id: 'data', name: 'Data team', kind: 'group' },
    moves: [
      {
        move: 'triage',
        from_name: null,
        to_name: 'Data team',
        to_kind: 'group',
        confidence: 0.9,
        reason: 'about numbers',
        actor: null,
        created_at: '2026-09-20T09:01:00Z',
      },
    ],
    reassign_to: [
      { id: 'default', name: 'Coordinators', kind: 'group' },
      { id: 'support', name: 'Support', kind: 'support_tracker' },
    ],
  }
  const queue = (responderQueue: boolean): Record<string, Handler> => ({
    'GET /api/issues/mine': () => json({ data: [], count: 0, responder_queue: responderQueue }),
    'GET /api/issues/assigned': () =>
      json({
        data: [{ ...OPEN_ONE, responder: TRIAGE.responder }],
        count: 1,
        responder_queue: true,
      }),
  })

  it('offers the scope only to a member of a responder group', async () => {
    mount(queue(false))
    await screen.findByText(/You haven/)
    expect(screen.queryByRole('link', { name: 'Assigned to my teams' })).toBeNull()
  })

  it('lists the reports assigned to the teams, with their reporter', async () => {
    mount(queue(true))
    await userEvent.click(await screen.findByRole('link', { name: 'Assigned to my teams' }))
    await screen.findByText('Export button does nothing')
    expect(screen.getByRole('columnheader', { name: 'Reporter' })).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Team' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: 'Data team' })).toBeInTheDocument()
    expect(calls.some((c) => c.path === '/api/issues/assigned')).toBe(true)
  })

  it('reassigns with a reason and the version it read', async () => {
    let posted: unknown = null
    mount(
      {
        ...queue(true),
        'GET /api/issues/i1': () => json({ ...DETAIL, triage: TRIAGE }),
        'POST /api/issues/i1/reassign': async (req) => {
          posted = await req.json()
          return json({ number: 42, version: 4, responder: TRIAGE.reassign_to[0] })
        },
      },
      PILOT + '?scope=assigned&report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Team: Data team')
    expect(within(panel).getByText('about numbers')).toBeInTheDocument()
    const button = within(panel).getByRole('button', { name: 'Reassign' })
    expect(button).toHaveAttribute('aria-disabled', 'true')
    await userEvent.click(within(panel).getByRole('combobox', { name: 'Reassign to' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Coordinators' }))
    await userEvent.type(within(panel).getByLabelText('Reason'), 'not numbers')
    await userEvent.click(within(panel).getByRole('button', { name: 'Reassign' }))
    await waitFor(() =>
      expect(posted).toEqual({ to: 'default', reason: 'not numbers', version: 3 }),
    )
    await toastShown('Moved #42 to Coordinators.')
  })

  it('does not offer a reassign on a report the support tracker holds', async () => {
    mount(
      {
        ...queue(true),
        'GET /api/issues/i1': () =>
          json({ ...DETAIL, external_key: 'TRACK-1', triage: { ...TRIAGE, reassign_to: [] } }),
      },
      PILOT + '?scope=assigned&report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText(/would withdraw it from support/)
    expect(within(panel).queryByRole('button', { name: 'Reassign' })).toBeNull()
  })

  it('withdraws a report from the support tracker and shows the withdraw waiting', async () => {
    let posted: unknown = null
    let detail: Record<string, unknown> = {
      ...DETAIL,
      external_key: 'TRACK-1',
      triage: {
        ...TRIAGE,
        responder: { id: 'support', name: 'Support', kind: 'support_tracker' },
        reassign_to: [TRIAGE.reassign_to[0]],
        withdraws: true,
        withdrawal: null,
      },
    }
    mount(
      {
        ...queue(true),
        'GET /api/issues/i1': () => json(detail),
        'POST /api/issues/i1/reassign': async (req) => {
          posted = await req.json()
          detail = {
            ...detail,
            triage: {
              ...TRIAGE,
              version: 4,
              withdraws: false,
              withdrawal: {
                key: 'TRACK-1',
                state: 'sending',
                outcome: null,
                error: null,
                released_at: '2026-09-20T10:00:00Z',
                answered_at: null,
              },
            },
          }
          return json({
            number: 42,
            version: 4,
            responder: TRIAGE.reassign_to[0],
            withdrawn_key: 'TRACK-1',
          })
        },
      },
      PILOT + '?scope=assigned&report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText(/support's ticket is closed as withdrawn/)
    await userEvent.click(within(panel).getByRole('combobox', { name: 'Reassign to' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Coordinators' }))
    await userEvent.type(within(panel).getByLabelText('Reason'), 'ours')
    await userEvent.click(within(panel).getByRole('button', { name: 'Reassign' }))
    await waitFor(() => expect(posted).toEqual({ to: 'default', reason: 'ours', version: 3 }))
    await toastShown('Moved #42 to Coordinators.')
  })

  it('marks a duplicate with the original, a reason and the version it read', async () => {
    let posted: unknown = null
    let detail: Record<string, unknown> = {
      ...DETAIL,
      triage: { ...TRIAGE, marks_duplicate: true },
    }
    mount(
      {
        ...queue(true),
        'GET /api/issues/i1': () => json(detail),
        'GET /api/issues/4': () => json({ detail: { error: 'issue_not_found' } }, 404),
        'GET /api/issues/7': () =>
          json({
            ...DETAIL,
            id: 'i7',
            number: 7,
            title: 'Table renders raw',
          }),
        'POST /api/issues/i1/duplicate': async (req) => {
          posted = await req.json()
          detail = {
            ...DETAIL,
            status: 'resolved',
            replies_open: false,
            duplicate_of: { id: 'i7', number: 7, can_open: true },
            triage: { ...TRIAGE, version: 4, marks_duplicate: false },
          }
          return json({
            number: 42,
            version: 4,
            duplicate_of: { id: 'i7', number: 7 },
            withdrawn_key: null,
            added: ['u1'],
            left_out: [{ user_id: 'u2', email: 'u2@test.com', reason: 'limit' }],
          })
        },
      },
      PILOT + '?scope=assigned&report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await userEvent.click(await within(panel).findByRole('button', { name: 'Mark as duplicate…' }))
    const button = within(panel).getByRole('button', { name: 'Mark as duplicate' })
    expect(button).toHaveAttribute('aria-disabled', 'true')
    const field = within(panel).getByLabelText('Duplicate of report')
    await userEvent.type(field, '#4')
    await within(panel).findByText('No report #4 you can see.')
    await userEvent.clear(field)
    await userEvent.type(field, '#7')
    await within(panel).findByText('#7 · Table renders raw')
    await userEvent.type(within(panel).getAllByLabelText('Reason').at(-1)!, 'same table')
    await userEvent.click(within(panel).getByRole('button', { name: 'Mark as duplicate of #7' }))
    await waitFor(() => expect(posted).toEqual({ of: 'i7', reason: 'same table', version: 3 }))
    await toastShown('Marked #42 a duplicate of #7. 1 person could not join #7.')
    await within(panel).findByText(/duplicate of #7, where it is tracked/)
    expect(within(panel).getByRole('button', { name: 'Open #7' })).toBeInTheDocument()
  })

  it('sends a released report back to the support tracker and shows it waiting', async () => {
    let posted: unknown = null
    const support = TRIAGE.reassign_to[1]
    let detail: Record<string, unknown> = {
      ...DETAIL,
      triage: { ...TRIAGE, reassign_to: [support], relinks: true, relink: null },
    }
    mount(
      {
        ...queue(true),
        'GET /api/issues/i1': () => json(detail),
        'POST /api/issues/i1/reassign': async (req) => {
          posted = await req.json()
          detail = {
            ...detail,
            triage: {
              ...TRIAGE,
              version: 4,
              responder: support,
              reassign_to: [],
              relinks: false,
              moves: [
                ...TRIAGE.moves,
                {
                  move: 'relink',
                  from_name: 'Data team',
                  to_name: 'Support',
                  to_kind: 'support_tracker',
                  confidence: null,
                  reason: 'misrouted',
                  actor: 'coord@test.com',
                  actor_source: 'agnes',
                  from_support: false,
                  created_at: '2026-09-21T10:00:00Z',
                },
              ],
              relink: {
                from_key: 'TRACK-1',
                state: 'sending',
                answered_key: null,
                error: null,
                relinked_at: '2026-09-21T10:00:00Z',
                answered_at: null,
              },
            },
          }
          return json({ number: 42, version: 4, responder: support, relinked_key: 'TRACK-1' })
        },
      },
      PILOT + '?scope=assigned&report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await userEvent.click(await within(panel).findByRole('combobox', { name: 'Reassign to' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Support' }))
    await userEvent.type(within(panel).getByLabelText('Reason'), 'misrouted')
    await userEvent.click(within(panel).getByRole('button', { name: 'Reassign' }))
    await waitFor(() => expect(posted).toEqual({ to: 'support', reason: 'misrouted', version: 3 }))
    await toastShown('Sent #42 to support again.')
  })
})

describe('Shared with me', () => {
  const PEOPLE = {
    max: 20,
    can_invite: true,
    can_remove: true,
    people: [
      {
        user_id: 'u2',
        email: 'bob@example.com',
        name: 'Bob',
        active: true,
        added_by: 'u1',
        added_by_name: 'Ada',
        added_at: '2026-09-20T10:00:00Z',
        you: false,
      },
    ],
  }

  it('lists the reports someone added you to under their own tab', async () => {
    mount(
      {
        'GET /api/issues/mine': () => json({ data: [], count: 0 }),
        'GET /api/issues/shared': () =>
          json({
            data: [{ ...OPEN_ONE, status: 'awaiting_customer' }],
            count: 1,
            facets: STATUS_FACETS,
          }),
      },
      PILOT + '?scope=shared',
    )
    await screen.findByText('Export button does nothing')
    expect(screen.getByRole('link', { name: 'Shared with me' })).toBeInTheDocument()
    expect(calls.some((c) => c.path === '/api/issues/shared')).toBe(true)
    const row = rowOf('Export button does nothing')
    expect(within(row).getByText('Waiting on reporter')).toBeInTheDocument()
    expect(within(row).queryByText('Waiting for your reply')).toBeNull()
    expect(
      screen.getByRole('button', { name: /^Edit filter — Status: Open, Waiting on reporter/ }),
    ).toBeInTheDocument()
  })

  it('finds someone by name, adds them and removes someone after a confirmation', async () => {
    let added: unknown = null
    let removed = ''
    let searched = ''
    mount(
      {
        'GET /api/issues/i1': () => json({ ...DETAIL, participants: PEOPLE }),
        'GET /api/issues/i1/participant-search': (req) => {
          searched = new URL(req.url).searchParams.get('q') ?? ''
          return json({ data: [{ user_id: 'u3', email: 'carol@example.com', name: 'Carol' }] })
        },
        'POST /api/issues/i1/participants': async (req) => {
          added = await req.json()
          return json({ added: true, participant: PEOPLE.people[0] })
        },
        'DELETE /api/issues/i1/participants/u2': (req) => {
          removed = new URL(req.url).pathname
          return new Response(null, { status: 204 })
        },
      },
      PILOT + '?report=i1',
    )
    await userEvent.type(
      await screen.findByRole('combobox', { name: 'Add a participant' }),
      'carol',
    )
    await userEvent.click(await screen.findByRole('option', { name: /Carol/ }))
    expect(searched).toBe('carol')
    await waitFor(() => expect(added).toEqual({ email: 'carol@example.com' }))
    await toastShown('Added carol@example.com to #42.')

    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    await screen.findByText('Remove Bob?')
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(removed).toBe('/api/issues/i1/participants/u2'))
  })
})

describe('MyIssuesPage list state and paging', () => {
  it('reads the status and filters from the address and keeps them across scopes and row links', async () => {
    const filters = encodeURIComponent(JSON.stringify({ category: ['performance'] }))
    mount(
      {
        'GET /api/issues/shared': (req) =>
          new URL(req.url).searchParams.get('status') === 'resolved'
            ? json({ data: [{ ...RESOLVED_ONE, id: 'i9', title: 'Shared and done' }], count: 1 })
            : json({ data: [], count: 0 }),
      },
      PILOT + `?status=resolved&order=created&f=${filters}`,
    )
    await screen.findByText('Dashboard is slow')
    expect(screen.getByRole('button', { name: /^Edit filter — Status: Resolved/ })).toBeVisible()
    expect(
      screen.getByRole('button', { name: /^Edit filter — Category: performance/ }),
    ).toBeVisible()
    const mine = calls.filter((c) => c.path === '/api/issues/mine').at(-1)!.query
    expect(mine.getAll('category')).toEqual(['performance'])
    expect(mine.get('order')).toBe('created')
    expect(
      within(rowOf('Dashboard is slow')).getByRole('link', { name: 'Dashboard is slow' }),
    ).toHaveAttribute('href', `/me/issues?status=resolved&f=${filters}&order=created&report=i2`)

    await userEvent.click(screen.getByRole('link', { name: 'Shared with me' }))
    await screen.findByText('Shared and done')
    expect(screen.getByRole('button', { name: /^Edit filter — Status: Resolved/ })).toBeVisible()
    const shared = calls.filter((c) => c.path === '/api/issues/shared').at(-1)!.query
    expect(shared.getAll('category')).toEqual(['performance'])
    expect(shared.get('order')).toBe('created')

    await userEvent.click(screen.getByRole('link', { name: 'My reports' }))
    await screen.findByText('Dashboard is slow')
    await userEvent.click(screen.getByRole('button', { name: 'Clear all' }))
    await screen.findByText('Export button does nothing')
    expect(
      calls
        .filter((c) => c.path === '/api/issues/mine')
        .at(-1)!
        .query.getAll('status'),
    ).toEqual([])
    await pickFilter('Status', 'Open')
    await waitFor(() =>
      expect(
        calls
          .filter((c) => c.path === '/api/issues/mine')
          .at(-1)!
          .query.getAll('status'),
      ).toEqual(['open']),
    )
    expect(
      within(rowOf('Export button does nothing')).getByRole('link', {
        name: 'Export button does nothing',
      }),
    ).toHaveAttribute('href', '/me/issues?status=open&order=created&report=i1')
  })

  it('counts every matching report, loads the rest and keeps them through a refresh', async () => {
    const third = { ...OPEN_ONE, id: 'i3', number: 44, title: 'Past the first page' }
    mount({
      'GET /api/issues/mine': (req) =>
        new URL(req.url).searchParams.get('offset') === '2'
          ? json({ data: [third], count: 1 })
          : json({
              data: [OPEN_ONE, { ...OPEN_ONE, id: 'i2', number: 43, title: 'Second' }],
              count: 2,
              truncated: { limit: 200, total: 3 },
            }),
    })
    await screen.findByText('Export button does nothing')
    expect(screen.getByText(/Loaded 2 of 3/)).toBeInTheDocument()
    expect(screen.queryByText('Past the first page')).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: 'Load more' }))
    await screen.findByText('Past the first page')
    expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull()

    const pagesBefore = calls.filter((c) => c.query.get('offset') === '2').length
    window.dispatchEvent(new Event('agnes:issue-reported'))
    await waitFor(() =>
      expect(calls.filter((c) => c.query.get('offset') === '2').length).toBeGreaterThan(
        pagesBefore,
      ),
    )
    expect(screen.getByText('Past the first page')).toBeInTheDocument()
    expect(screen.getByText('Export button does nothing')).toBeInTheDocument()
  })
})
