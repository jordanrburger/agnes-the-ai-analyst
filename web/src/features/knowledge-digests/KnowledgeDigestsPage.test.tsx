import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { shownToastTexts } from '../../test-toasts'

// The pilot renders at its real route so the recomposed page — hooks plus one
// <IndexPage> — is exercised exactly as production mounts it (see
// src/server-gate.test.tsx for the same pattern against the SPA shell).
const PILOT = '/admin/knowledge-digests'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown; headers: Headers }[] = []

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
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    calls.push({
      method: req.method,
      path: url.pathname,
      body: text ? JSON.parse(text) : null,
      headers: req.headers,
    })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const ARCHITECTURE = {
  id: 'd1',
  slug: 'arch',
  title: 'Architecture',
  status: 'fresh',
  status_reason: null as string | null,
  source_corpus_ids: ['c1'],
  generated_at: '2026-09-20T10:00:00Z' as string | null,
  model: 'claude-sonnet-5' as string | null,
}
const OPERATIONS = {
  ...ARCHITECTURE,
  id: 'd2',
  slug: 'ops',
  title: 'Operations',
  status: 'stale',
  status_reason: 'source changed',
  source_corpus_ids: [],
  generated_at: null,
  model: null,
}
const SECURITY = {
  ...ARCHITECTURE,
  id: 'd3',
  slug: 'sec',
  title: 'Security',
  status: 'pending',
  source_corpus_ids: ['c1', 'c2'],
  generated_at: null,
  model: null,
}
const DIGESTS = [ARCHITECTURE, OPERATIONS, SECURITY]

// The detail GET returns the preview row plus `instructions`.
const detailOf = (d: (typeof DIGESTS)[number]) => ({ ...d, instructions: `how to keep ${d.slug}` })

// One macrotask: enough for a resolved fetch to travel through openapi-fetch,
// `unwrap` and the component's `.then` before we assert nothing moved.
const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))))

const editDialog = (name = 'Edit digest') => screen.queryByRole('dialog', { name })

function rowOf(title: string) {
  return screen.getByText(title).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/admin/knowledge-digests', () => json({ items: DIGESTS }))
  handlers.set('GET /api/collections', () =>
    json({
      items: [
        { id: 'c1', name: 'Docs' },
        { id: 'c2', name: 'Runbooks' },
      ],
    }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  // Node's Request rejects relative URLs, hence the absolute base in tests only.
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Agnes', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PILOT] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('KnowledgeDigestsPage', () => {
  it('renders one row per digest with the legacy status pills', async () => {
    mount()
    await screen.findByText('Architecture')
    expect(screen.getByText('Fresh')).toHaveClass('status-pill', 'status-fresh')
    expect(screen.getByText('Stale')).toHaveAttribute('title', 'source changed')
    expect(screen.getByText('Pending')).toHaveClass('status-pending')
    expect(screen.queryByText('Loading digests…')).toBeNull()
    expect(screen.getAllByText('never')).toHaveLength(2)
  })

  it('wraps each row in the markup the shared stylesheet targets', async () => {
    mount()
    await screen.findByText('Architecture')
    const row = rowOf('Architecture')
    expect(row.querySelector('.kd-title')).toHaveTextContent('Architecture')
    expect(row.querySelector('.kd-slug')).toHaveTextContent('arch')
    const actions = row.querySelector('.row-actions') as HTMLElement
    expect(
      within(actions)
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual(['Edit', 'Delete'])
  })

  it('registers its table wrap with the shared scroll-cue module', async () => {
    // table_scroll_cue.js binds every .data-table-wrap it finds at
    // DOMContentLoaded — which on an SPA page is before React has rendered one.
    // Its MutationObserver watches an already-bound wrap's subtree, not the
    // document, so a wrap mounted later is never adopted and the pinned-actions
    // column loses the shadow that says the table continues underneath it.
    const scan = vi.fn()
    vi.stubGlobal('AgnesTableScrollCue', { scan, update: vi.fn() })
    mount()
    await screen.findByText('Architecture')
    expect(scan).toHaveBeenCalled()
  })

  it('renders without the scroll-cue module present', async () => {
    vi.stubGlobal('AgnesTableScrollCue', undefined)
    mount()
    await screen.findByText('Architecture')
  })

  it('shows the empty state when there are no digests', async () => {
    mount({ 'GET /api/admin/knowledge-digests': () => json({ items: [] }) })
    await screen.findByText('No maintained digests yet')
    expect(screen.queryByText('Loading digests…')).toBeNull()
  })

  it('offers the collections from /api/collections as sources', async () => {
    mount()
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.click(screen.getByLabelText('Source collections'))
    expect(await screen.findByRole('option', { name: 'Docs' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Runbooks' })).toBeInTheDocument()
  })

  it('shows the no-match row when the filter excludes everything', async () => {
    mount()
    await screen.findByText('Architecture')
    await userEvent.type(screen.getByLabelText('Filter by slug or title'), 'zzz')
    expect(screen.getByText('No matches for "zzz"').closest('[data-state-kind]')).toHaveAttribute(
      'data-state-kind',
      'nothing_found',
    )
    expect(screen.queryByText('No maintained digests yet')).toBeNull()
  })

  it('shows a required error on each empty field and sends nothing', async () => {
    mount()
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.type(screen.getByLabelText('Title'), '   ')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Title is required')).toBeInTheDocument()
    expect(screen.getByText('Slug is required')).toBeInTheDocument()
    expect(screen.getByText('Instructions are required')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('refuses a slug the server would reject', async () => {
    mount()
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.type(screen.getByLabelText('Title'), 'Architecture')
    await userEvent.type(screen.getByLabelText('Slug'), 'Bad Slug')
    await userEvent.type(screen.getByLabelText('Standing instructions'), 'Keep it current')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText(/Use lowercase letters, digits/)).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('shows a failed save inside the form, not as a toast', async () => {
    mount({ 'POST /api/admin/knowledge-digests': () => json({ detail: 'slug_exists' }, 409) })
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.type(screen.getByLabelText('Title'), 'Architecture')
    await userEvent.type(screen.getByLabelText('Slug'), 'arch')
    await userEvent.type(screen.getByLabelText('Standing instructions'), 'Keep it current')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    const dialog = editDialog('New digest') as HTMLElement
    expect(await within(dialog).findByText(/Save failed: .*slug_exists/)).toBeInTheDocument()
    expect(screen.getByLabelText('Title')).toHaveValue('Architecture')
    expect(shownToastTexts().some((t) => t.startsWith('Save failed'))).toBe(false)
  })

  it('closes on Cancel without saving', async () => {
    mount()
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.type(screen.getByLabelText('Title'), 'Architecture')
    const dialog = editDialog('New digest') as HTMLElement
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(editDialog('New digest')).toBeNull())
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('creates a digest with the legacy POST body and the CSRF header', async () => {
    mount({
      'POST /api/admin/knowledge-digests': () =>
        json(
          {
            id: 'd4',
            slug: 'arch',
            title: 'Architecture',
            status: 'pending',
            status_reason: null,
            source_corpus_ids: [],
            generated_at: null,
            model: null,
          },
          201,
        ),
    })
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.type(screen.getByLabelText('Title'), 'Architecture')
    await userEvent.type(screen.getByLabelText('Slug'), 'arch')
    await userEvent.type(screen.getByLabelText('Standing instructions'), 'Keep it current')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('Digest created')
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.body).toEqual({
      slug: 'arch',
      title: 'Architecture',
      instructions: 'Keep it current',
      source_corpus_ids: [],
    })
    expect(post?.headers.get('X-CSRF-Token')).toBe('csrf-test')
  })

  it('deletes after confirmation and reports it', async () => {
    mount({ 'DELETE /api/admin/knowledge-digests/d2': () => new Response(null, { status: 204 }) })
    await screen.findByText('Operations')
    const row = screen.getByText('Operations').closest('tr')
    await userEvent.click(within(row as HTMLElement).getByRole('button', { name: 'Delete' }))
    expect(
      screen.getByText('Remove "Operations"? Any resource grants for it will also be removed.'),
    ).toBeInTheDocument()
    // Several buttons read "Delete" (one per row + the confirm button): scope to the dialog.
    const dialog = screen.getByRole('dialog', { name: 'Delete digest?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await screen.findByText('Digest deleted')
    expect(
      calls.some((c) => c.method === 'DELETE' && c.path === '/api/admin/knowledge-digests/d2'),
    ).toBe(true)
  })

  it('opens the digest asked for last when an earlier detail reply arrives late', async () => {
    let replyForArchitecture: ((r: Response) => void) | undefined
    mount({
      'GET /api/admin/knowledge-digests/d1': () =>
        new Promise<Response>((resolve) => {
          replyForArchitecture = resolve
        }),
      'GET /api/admin/knowledge-digests/d2': () => json(detailOf(OPERATIONS)),
    })
    await screen.findByText('Architecture')
    await userEvent.click(within(rowOf('Architecture')).getByRole('button', { name: 'Edit' }))
    await userEvent.click(within(rowOf('Operations')).getByRole('button', { name: 'Edit' }))
    await waitFor(() => expect(screen.getByLabelText('Title')).toHaveValue('Operations'))

    replyForArchitecture?.(json(detailOf(ARCHITECTURE)))
    await settle()

    expect(screen.getByLabelText('Title')).toHaveValue('Operations')
    expect(screen.getByLabelText('Slug')).toHaveValue('ops')
  })

  it('disables Save while the save request is in flight, like the legacy page', async () => {
    let finishSave: ((r: Response) => void) | undefined
    mount({
      'POST /api/admin/knowledge-digests': () =>
        new Promise<Response>((resolve) => {
          finishSave = resolve
        }),
    })
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.type(screen.getByLabelText('Title'), 'Architecture')
    await userEvent.type(screen.getByLabelText('Slug'), 'arch')
    await userEvent.type(screen.getByLabelText('Standing instructions'), 'Keep it current')

    const save = screen.getByRole('button', { name: 'Save' })
    await userEvent.click(save)
    await waitFor(() => expect(save).toBeDisabled())
    await userEvent.click(save)

    finishSave?.(json({ ...ARCHITECTURE, id: 'd4' }, 201))
    await screen.findByText('Digest created')
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)
  })

  it('disables Delete while the delete request is in flight, like the legacy page', async () => {
    let finishDelete: ((r: Response) => void) | undefined
    mount({
      'DELETE /api/admin/knowledge-digests/d2': () =>
        new Promise<Response>((resolve) => {
          finishDelete = resolve
        }),
    })
    await screen.findByText('Operations')
    await userEvent.click(within(rowOf('Operations')).getByRole('button', { name: 'Delete' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete digest?' })
    const confirm = within(dialog).getByRole('button', { name: 'Delete' })
    await userEvent.click(confirm)
    await waitFor(() => expect(confirm).toBeDisabled())
    await userEvent.click(confirm)

    finishDelete?.(new Response(null, { status: 204 }))
    await screen.findByText('Digest deleted')
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(1)
  })

  it('keeps a later confirmation open when an earlier delete finishes', async () => {
    let finishFirst: ((r: Response) => void) | undefined
    mount({
      'DELETE /api/admin/knowledge-digests/d2': () =>
        new Promise<Response>((resolve) => {
          finishFirst = resolve
        }),
    })
    await screen.findByText('Operations')
    const confirm = screen.getByRole('dialog', { name: 'Delete digest?' })
    await userEvent.click(within(rowOf('Operations')).getByRole('button', { name: 'Delete' }))
    await userEvent.click(within(confirm).getByRole('button', { name: 'Delete' }))
    await waitFor(() =>
      expect(within(confirm).getByRole('button', { name: 'Delete' })).toBeDisabled(),
    )
    await userEvent.click(within(confirm).getByRole('button', { name: 'Cancel' }))
    await userEvent.click(within(rowOf('Security')).getByRole('button', { name: 'Delete' }))
    expect(screen.getByText(/Remove "Security"/)).toBeInTheDocument()

    finishFirst?.(new Response(null, { status: 204 }))
    await screen.findByText('Digest deleted')

    expect(confirm).toHaveClass('is-open')
    expect(screen.getByText(/Remove "Security"/)).toBeInTheDocument()
  })

  it('leaves a new confirmation usable while an earlier delete is still running', async () => {
    let finishFirst: ((r: Response) => void) | undefined
    mount({
      'DELETE /api/admin/knowledge-digests/d2': () =>
        new Promise<Response>((resolve) => {
          finishFirst = resolve
        }),
    })
    await screen.findByText('Operations')
    const confirm = screen.getByRole('dialog', { name: 'Delete digest?' })
    await userEvent.click(within(rowOf('Operations')).getByRole('button', { name: 'Delete' }))
    await userEvent.click(within(confirm).getByRole('button', { name: 'Delete' }))
    await waitFor(() =>
      expect(within(confirm).getByRole('button', { name: 'Delete' })).toBeDisabled(),
    )
    await userEvent.click(within(confirm).getByRole('button', { name: 'Cancel' }))
    await userEvent.click(within(rowOf('Security')).getByRole('button', { name: 'Delete' }))

    // The request still running is Operations'; it says nothing about Security.
    expect(within(confirm).getByRole('button', { name: 'Delete' })).toBeEnabled()
    finishFirst?.(new Response(null, { status: 204 }))
    await screen.findByText('Digest deleted')
  })

  it('leaves a new form savable while an earlier save is still running', async () => {
    let finishFirst: ((r: Response) => void) | undefined
    mount({
      'POST /api/admin/knowledge-digests': () =>
        new Promise<Response>((resolve) => {
          finishFirst = resolve
        }),
      'GET /api/admin/knowledge-digests/d2': () => json(detailOf(OPERATIONS)),
      'PUT /api/admin/knowledge-digests/d2': () => json(detailOf(OPERATIONS)),
    })
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    const edit = editDialog('New digest') as HTMLElement
    await userEvent.type(screen.getByLabelText('Title'), 'Architecture')
    await userEvent.type(screen.getByLabelText('Slug'), 'arch')
    await userEvent.type(screen.getByLabelText('Standing instructions'), 'Keep it current')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled())

    await userEvent.click(within(edit).getByRole('button', { name: 'Cancel' }))
    await userEvent.click(within(rowOf('Operations')).getByRole('button', { name: 'Edit' }))
    await screen.findByDisplayValue('how to keep ops')

    // The request still running is the create's; it says nothing about this form.
    const save = screen.getByRole('button', { name: 'Save' })
    expect(save).toBeEnabled()
    await userEvent.click(save)
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))

    finishFirst?.(json({ ...ARCHITECTURE, id: 'd4' }, 201))
    await screen.findByText('Digest created')
  })

  it('refuses a second save for the digest an earlier save is still writing', async () => {
    let finishFirst: ((r: Response) => void) | undefined
    mount({
      'GET /api/admin/knowledge-digests/d2': () => json(detailOf(OPERATIONS)),
      'PUT /api/admin/knowledge-digests/d2': () =>
        new Promise<Response>((resolve) => {
          finishFirst = resolve
        }),
    })
    await screen.findByText('Operations')
    await userEvent.click(within(rowOf('Operations')).getByRole('button', { name: 'Edit' }))
    await screen.findByDisplayValue('how to keep ops')
    const edit = editDialog() as HTMLElement
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled())

    // Dismissed and reopened on the SAME digest while its PUT is still out. The
    // form is a different one, but it writes what the request in flight writes:
    // letting it save would race two writes for one digest, and whichever landed
    // last would win.
    await userEvent.click(within(edit).getByRole('button', { name: 'Cancel' }))
    await userEvent.click(within(rowOf('Operations')).getByRole('button', { name: 'Edit' }))
    await screen.findByRole('dialog', { name: 'Edit digest' })

    const save = screen.getByRole('button', { name: 'Save' })
    expect(save).toBeDisabled()
    await userEvent.click(save)
    expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(1)

    finishFirst?.(json(detailOf(OPERATIONS)))
    await screen.findByText('Digest updated')
  })

  it('closes the edit form on Escape but not on a click inside it', async () => {
    mount()
    await screen.findByText('Architecture')
    await userEvent.click(screen.getByRole('button', { name: '+ New digest' }))
    await userEvent.click(screen.getByLabelText('Title'))
    expect(editDialog('New digest')).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(editDialog('New digest')).toBeNull())
  })

  it('closes the delete confirmation on a backdrop click but not on a click inside the card', async () => {
    mount()
    await screen.findByText('Architecture')
    const confirm = screen.getByRole('dialog', { name: 'Delete digest?' })
    await userEvent.click(within(rowOf('Operations')).getByRole('button', { name: 'Delete' }))
    expect(confirm).toHaveClass('is-open')
    await userEvent.click(confirm.querySelector('.modal-card') as HTMLElement)
    expect(confirm).toHaveClass('is-open')
    await userEvent.click(confirm)
    expect(confirm).not.toHaveClass('is-open')
  })

  it('keeps a newer form open when an earlier save finishes', async () => {
    let finishArchitecture: ((r: Response) => void) | undefined
    mount({
      'GET /api/admin/knowledge-digests/d1': () => json(detailOf(ARCHITECTURE)),
      'GET /api/admin/knowledge-digests/d2': () => json(detailOf(OPERATIONS)),
      'PUT /api/admin/knowledge-digests/d1': () =>
        new Promise<Response>((resolve) => {
          finishArchitecture = resolve
        }),
    })
    await screen.findByText('Architecture')

    await userEvent.click(within(rowOf('Architecture')).getByRole('button', { name: 'Edit' }))
    await waitFor(() => expect(screen.getByLabelText('Title')).toHaveValue('Architecture'))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))

    await userEvent.click(within(rowOf('Operations')).getByRole('button', { name: 'Edit' }))
    await waitFor(() => expect(screen.getByLabelText('Title')).toHaveValue('Operations'))
    await userEvent.type(screen.getByLabelText('Title'), ' rewritten')

    finishArchitecture?.(json(detailOf(ARCHITECTURE)))
    await screen.findByText('Digest updated')

    expect(editDialog()).toBeInTheDocument()
    expect(screen.getByLabelText('Title')).toHaveValue('Operations rewritten')
  })

  it('does not reopen an edit the admin dismissed while it was loading', async () => {
    let replyForOperations: ((r: Response) => void) | undefined
    mount({
      'GET /api/admin/knowledge-digests/d1': () => json(detailOf(ARCHITECTURE)),
      'GET /api/admin/knowledge-digests/d2': () =>
        new Promise<Response>((resolve) => {
          replyForOperations = resolve
        }),
    })
    await screen.findByText('Architecture')

    await userEvent.click(within(rowOf('Architecture')).getByRole('button', { name: 'Edit' }))
    await waitFor(() => expect(screen.getByLabelText('Title')).toHaveValue('Architecture'))
    // The open modal makes the page inert; a click on a row behind it reaches it only via fireEvent.
    fireEvent.click(within(rowOf('Operations')).getByRole('button', { name: 'Edit', hidden: true }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(editDialog()).toBeNull())

    replyForOperations?.(json(detailOf(OPERATIONS)))
    await settle()

    expect(editDialog()).toBeNull()
  })

  it('shows the legacy failure text when the list request fails', async () => {
    mount({ 'GET /api/admin/knowledge-digests': () => json({ detail: 'boom' }, 500) })
    await screen.findByText('Failed to load: boom')
  })
})
