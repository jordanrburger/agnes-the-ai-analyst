import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

const PAGE = '/library/q3-reports'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; search: string; body: unknown }[] = []

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const FILE = {
  id: 'f1',
  filename: 'plan.pdf',
  file_type: 'pdf',
  size_bytes: 2048,
  size_label: '2.0 KB',
  processing_status: 'rejected',
  reason: 'unsupported layout',
  from_archive: false,
  path: 'Reports/2026/plan.pdf',
  path_segments: ['Reports', '2026'],
  download_href: '/api/collections/col_1/files/f1/raw?download=true',
}

const pageBody = (over: Record<string, unknown> = {}) => ({
  id: 'col_1',
  slug: 'q3-reports',
  name: 'Q3 reports',
  description: 'Quarterly reporting pack.',
  created_at: '2026-10-01T10:00:00Z',
  files_total_all: 2,
  files_indexed_total: 1,
  single_file: null,
  files: [FILE],
  files_total: 2,
  files_page: 1,
  files_page_size: 25,
  files_total_pages: 1,
  q: '',
  status: '',
  folder: '',
  folder_root: '',
  subfolders: [],
  status_counts: [
    { status: 'indexed', count: 1 },
    { status: 'rejected', count: 1 },
  ],
  folder_link_refused: false,
  folder_reindex: null,
  owner_name: 'Ada',
  visibility: 'private',
  can_share: true,
  can_manage: true,
  can_edit: true,
  is_admin: true,
  source_managed_by: null,
  source_label: null,
  sharepoint_visible_to: null,
  facts_available: false,
  ...over,
})

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const target = typeof input === 'string' ? new URL(input, 'http://localhost').href : input
    const req = new Request(target, init ? { ...init, signal: undefined } : init)
    const url = new URL(req.url)
    const text = req.method === 'GET' || req.method === 'DELETE' ? '' : await req.clone().text()
    calls.push({ method: req.method, path: url.pathname, search: url.search, body: text || null })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const mount = (overrides: Record<string, Handler> = {}, entry = PAGE) => {
  handlers.set('GET /api/library/collections/q3-reports', () => json(pageBody()))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: true, can_chat: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/library/{slug}',
    routes: [
      {
        path: '/library/{slug}',
        spa: true,
        detail_back: { href: '/knowledge?tab=files&open=col_1', label: 'Knowledge' },
      },
      { path: '/library/{slug}/f/{file_id}', spa: true },
    ],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('/library/{slug}', () => {
  it('shows the collection, its files and the rail facts', async () => {
    mount()
    expect(await screen.findByRole('heading', { name: 'Q3 reports' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Knowledge' })).toHaveAttribute(
      'href',
      '/knowledge?tab=files&open=col_1',
    )
    expect(screen.getByText('2 files')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /plan\.pdf/ })).toHaveAttribute(
      'href',
      '/library/q3-reports/f/f1',
    )
    expect(screen.getByText('unsupported layout')).toBeInTheDocument()
    expect(screen.getByText('Rejected')).toBeInTheDocument()
    expect(screen.getByText('1 of 2')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Filter' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Search' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Add files/ })).toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: 'Sharing: Private — only you can see this. Change who can see Q3 reports.',
      }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Ask Agnes/ })).toHaveAttribute(
      'href',
      `/chat?q=${encodeURIComponent('Search the Q3 reports collection and answer from its files.')}`,
    )
    expect(screen.queryByText('How this is used')).not.toBeInTheDocument()
    expect(screen.queryByText('Add files', { selector: 'h2, h3' })).not.toBeInTheDocument()
  })

  it('stays on the collection when only one of its files is readable', async () => {
    const single = { ...FILE, processing_status: 'indexed', reason: null }
    mount({
      'GET /api/library/collections/q3-reports': () =>
        json(
          pageBody({
            files_total_all: 1,
            files_total: 1,
            single_file: single,
            files: [single],
            opens_as_file: false,
          }),
        ),
    })
    expect(await screen.findByRole('heading', { name: 'Q3 reports' })).toBeInTheDocument()
    expect(calls.some((c) => c.path.includes('/files/'))).toBe(false)
  })

  it('lists subfolders first and links them to their own view', async () => {
    mount({
      'GET /api/library/collections/q3-reports': () =>
        json(
          pageBody({
            folder: 'Reports',
            folder_root: 'Reports',
            files: [],
            files_total: 0,
            subfolders: [
              { name: '2026', path: 'Reports/2026', files: 3, updated_at: '2026-10-02T10:00:00Z' },
            ],
          }),
        ),
    })
    expect(await screen.findByRole('link', { name: /2026/ })).toHaveAttribute(
      'href',
      '/library/q3-reports?folder=Reports%2F2026',
    )
    expect(screen.getByText('3 files')).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Folder' })).not.toBeInTheDocument()
  })

  it('shows the folder trail inside a subfolder and asks for that folder', async () => {
    mount(
      {
        'GET /api/library/collections/q3-reports': () =>
          json(pageBody({ folder: 'Reports/2026', folder_root: 'Reports' })),
      },
      `${PAGE}?folder=Reports%2F2026`,
    )
    const trail = await screen.findByRole('navigation', { name: 'Folder' })
    expect(within(trail).getByRole('link', { name: 'Q3 reports' })).toHaveAttribute(
      'href',
      '/library/q3-reports',
    )
    expect(within(trail).getByText('2026')).toHaveAttribute('aria-current', 'page')
    expect(calls.find((c) => c.path === '/api/library/collections/q3-reports')?.search).toBe(
      '?folder=Reports%2F2026',
    )
  })

  it('opens a one-file collection as its file page', async () => {
    const single = { ...FILE, processing_status: 'indexed', reason: null, path_segments: [] }
    mount({
      'GET /api/library/collections/q3-reports': () =>
        json(
          pageBody({
            files_total_all: 1,
            files_total: 1,
            single_file: single,
            files: [single],
            opens_as_file: true,
          }),
        ),
      'GET /api/library/collections/q3-reports/files/f1': () =>
        json({ detail: 'file_not_found' }, 404),
    })
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/library/collections/q3-reports/files/f1')).toBe(
        true,
      ),
    )
  })

  it('passes the search and status to the API, counts the matches and searches inside files', async () => {
    mount(
      {
        'GET /api/library/collections/q3-reports': () =>
          json(pageBody({ q: 'plan', status: 'rejected', files_total: 1, folder: null })),
        'GET /api/collections/search': () => json({ results: [], hint: 'Try fewer words.' }),
      },
      `${PAGE}?q=plan&status=rejected`,
    )
    expect(await screen.findByRole('heading', { name: 'File names 1' })).toBeInTheDocument()
    expect(screen.getByRole('searchbox', { name: 'Search files' })).toHaveValue('plan')
    expect(screen.getByText('Reports / 2026')).toBeInTheDocument()
    expect(calls.find((c) => c.path === '/api/library/collections/q3-reports')?.search).toBe(
      '?q=plan&status=rejected',
    )
    expect(await screen.findByText(/No other file mentions “plan”\./)).toBeInTheDocument()
  })

  it('adds dropped files to the open folder and says where they went', async () => {
    mount(
      {
        'GET /api/library/collections/q3-reports': () =>
          json(pageBody({ folder: 'Reports/2026', folder_root: 'Reports' })),
        'POST /api/collections/col_1/files': () => json({ uploaded: [] }, 201),
      },
      `${PAGE}?folder=Reports%2F2026`,
    )
    const search = await screen.findByRole('searchbox', { name: 'Search files' })
    const file = new File(['a,b'], 'budget.csv', { type: 'text/csv' })
    fireEvent.drop(search, { dataTransfer: { types: ['Files'], files: [file] } })
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'POST')?.body).toMatch(/Reports\/2026\/budget\.csv/),
    )
    expect(await screen.findByText('Added 1 file to 2026')).toBeInTheDocument()
  })

  it('asks before replacing a file with the same name in the open folder', async () => {
    const user = userEvent.setup()
    mount(
      {
        'GET /api/library/collections/q3-reports': () =>
          json(pageBody({ folder: 'Reports/2026', folder_root: 'Reports' })),
        'POST /api/collections/col_1/files': () => json({ uploaded: [] }, 201),
      },
      `${PAGE}?folder=Reports%2F2026`,
    )
    const search = await screen.findByRole('searchbox', { name: 'Search files' })
    const file = new File(['%PDF'], 'plan.pdf', { type: 'application/pdf' })
    fireEvent.drop(search, { dataTransfer: { types: ['Files'], files: [file] } })
    const dialog = await screen.findByRole('dialog', { name: 'Replace “plan.pdf”?' })
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    await user.click(within(dialog).getByRole('button', { name: 'Replace' }))
    expect(await screen.findByText('Replaced 1 file in 2026')).toBeInTheDocument()
  })

  it('adds a file dropped during a search to the folder the search started from', async () => {
    mount(
      {
        'GET /api/library/collections/q3-reports': (req) =>
          json(
            new URL(req.url).searchParams.get('q')
              ? pageBody({ q: 'plan', folder: null })
              : pageBody({ folder: 'Reports/2026', folder_root: 'Reports', files: [] }),
          ),
        'GET /api/collections/search': () => json({ results: [], hint: '' }),
        'POST /api/collections/col_1/files': () => json({ uploaded: [] }, 201),
      },
      `${PAGE}?q=plan&folder=Reports%2F2026`,
    )
    const search = await screen.findByRole('searchbox', { name: 'Search files' })
    const file = new File(['a,b'], 'budget.csv', { type: 'text/csv' })
    fireEvent.drop(search, { dataTransfer: { types: ['Files'], files: [file] } })
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'POST')?.body).toMatch(/Reports\/2026\/budget\.csv/),
    )
  })

  it('adds a separate root copy then replaces it in a filtered legacy folder', async () => {
    const user = userEvent.setup()
    const paths = new Set(['//budget.csv'])
    const uploaded: string[] = []
    mount(
      {
        'GET /api/library/collections/q3-reports': () => {
          const files = Array.from(paths, (path) => ({
            ...FILE,
            id: path,
            filename: 'budget.csv',
            path,
          }))
          return json(
            pageBody({
              files,
              files_total_all: files.length,
              single_file: files[0],
              opens_as_file: files.length === 1,
            }),
          )
        },
        'GET /api/collections/search': () => json({ results: [], hint: '' }),
        'POST /api/collections/col_1/files': async (req) => {
          const body = await req.text()
          const path = body.match(/name="paths"\r?\n\r?\n([^\r\n]+)/)?.[1] ?? ''
          uploaded.push(path)
          paths.add(path)
          return json({ uploaded: [] }, 201)
        },
      },
      `${PAGE}?folder=%2F&q=budget&status=rejected`,
    )
    const box = await screen.findByRole('searchbox', { name: 'Search files' })
    const drop = () =>
      fireEvent.drop(box, {
        dataTransfer: { types: ['Files'], files: [new File(['data'], 'budget.csv')] },
      })
    drop()
    const copy = await screen.findByRole('dialog', { name: 'Add another “budget.csv”?' })
    await user.click(within(copy).getByRole('button', { name: 'Add anyway' }))
    await waitFor(() => expect(uploaded).toEqual(['budget.csv']))
    drop()
    const replace = await screen.findByRole('dialog', { name: 'Replace “budget.csv”?' })
    await user.click(within(replace).getByRole('button', { name: 'Replace' }))
    await waitFor(() => expect(uploaded).toEqual(['budget.csv', 'budget.csv']))
    expect(Array.from(paths)).toEqual(['//budget.csv', 'budget.csv'])
  })

  it('refuses a drop that holds two files with the same name', async () => {
    mount({}, PAGE)
    const search = await screen.findByRole('searchbox', { name: 'Search files' })
    const a = new File(['a'], 'notes.md')
    const b = new File(['b'], 'notes.md')
    fireEvent.drop(search, { dataTransfer: { types: ['Files'], files: [a, b] } })
    expect(
      await screen.findByText('Two files are named “notes.md”. Add them one at a time.'),
    ).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })

  it('keeps the open folder while searching, so clearing the search returns to it', async () => {
    const user = userEvent.setup()
    mount(
      {
        'GET /api/library/collections/q3-reports': (req) =>
          json(
            new URL(req.url).searchParams.get('q')
              ? pageBody({ q: 'plan', folder: null })
              : pageBody({ folder: 'Reports/2026', folder_root: 'Reports' }),
          ),
        'GET /api/collections/search': () => json({ results: [], hint: '' }),
      },
      `${PAGE}?folder=Reports%2F2026`,
    )
    const box = await screen.findByRole('searchbox', { name: 'Search files' })
    await user.type(box, 'plan')
    await screen.findByRole('heading', { name: /File names/ })
    expect(screen.getByRole('note')).toHaveTextContent(
      'Searching all of Q3 reports, not only 2026.',
    )
    await user.clear(box)
    const trail = await screen.findByRole('navigation', { name: 'Folder' })
    expect(within(trail).getByText('2026')).toHaveAttribute('aria-current', 'page')
  })

  it('names the groups a sharer shared with, and only a reader’s own groups to a reader', async () => {
    mount({
      'GET /api/library/collections/q3-reports': () =>
        json(pageBody({ visibility: 'shared', shared_with: ['Finance team', 'Leadership'] })),
    })
    expect(await screen.findByText('Shared with Finance team, Leadership')).toBeInTheDocument()
  })

  it('tells a reader which of their groups gives them access', async () => {
    mount({
      'GET /api/library/collections/q3-reports': () =>
        json(
          pageBody({
            visibility: 'shared',
            shared_with: ['Finance team'],
            can_share: false,
            can_manage: false,
            can_edit: false,
          }),
        ),
    })
    expect(await screen.findByText('You have access through Finance team')).toBeInTheDocument()
  })

  it('deletes a file from its row menu after confirming', async () => {
    const user = userEvent.setup()
    mount({
      'DELETE /api/collections/col_1/files/f1': () => new Response(null, { status: 204 }),
    })
    await user.click(await screen.findByRole('button', { name: 'More for plan.pdf' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Delete file' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete “plan.pdf”?' })
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === 'DELETE' && c.path === '/api/collections/col_1/files/f1'),
      ).toBe(true),
    )
  })

  it('names the source and hides upload and delete for a managed collection', async () => {
    const user = userEvent.setup()
    mount({
      'GET /api/library/collections/q3-reports': () =>
        json(
          pageBody({
            source_managed_by: 'Finance SharePoint',
            sharepoint_visible_to: ['Finance', 'Ops'],
          }),
        ),
    })
    expect(await screen.findByText(/The Finance SharePoint connection keeps/)).toBeInTheDocument()
    expect(
      screen.getByText(/In SharePoint, this folder is visible to Finance, Ops/),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Add files/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'More for plan.pdf' }))
    expect(screen.queryByRole('menuitem', { name: 'Delete file' })).not.toBeInTheDocument()
  })

  it('shows the not-found state for a 404', async () => {
    mount({
      'GET /api/library/collections/q3-reports': () =>
        json({ detail: 'collection_not_found' }, 404),
    })
    expect(await screen.findByText('This collection no longer exists.')).toBeInTheDocument()
  })
})
