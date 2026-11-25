import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { DETAIL_QUERY_KEY } from '../data-app-detail/keys'
import type { DataAppDetail } from '../data-app-detail/types'
import { CodeSection } from './CodeSection'

vi.mock('@keboola/design/editors', () => ({
  CodeEditor: ({
    value,
    onChange,
    ariaLabel,
  }: {
    value: string
    onChange?: (next: string) => void
    ariaLabel?: string
  }) => (
    <textarea
      aria-label={ariaLabel}
      value={value}
      onChange={(event) => onChange?.(event.target.value)}
    />
  ),
}))

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const LIMITS = {
  open_max_bytes: 524288,
  upload_max_file_bytes: 5242880,
  upload_max_bytes: 26214400,
  upload_max_files: 500,
}

const TREE = {
  ref: 'live',
  sha: 'a'.repeat(40),
  base_sha: null,
  truncated: false,
  limits: LIMITS,
  entries: [{ path: 'public/app.js', size: 12, binary: false, status: null }],
}

function stubServer() {
  const calls: string[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(
      typeof input === 'string' ? input : input instanceof URL ? input.href : input.url,
      'http://localhost',
    )
    const { pathname } = url
    calls.push(`${init?.method ?? (input instanceof Request ? input.method : 'GET')} ${pathname}`)
    if (pathname.endsWith('/code/tree')) return json(TREE)
    if (pathname.endsWith('/code/file'))
      return json({
        path: 'public/app.js',
        sha: 'f1',
        size: 12,
        binary: false,
        too_large: false,
        text: 'let x = 1\n',
      })
    if (pathname.endsWith('/code/changes'))
      return json({
        base_sha: null,
        head_sha: 'h1',
        files: [],
        commits: [],
        undeployed_main: [],
        behind: null,
      })
    if (pathname.endsWith('/code/commit')) return json({ sha: 'c'.repeat(40), reload: 'none' })
    if (pathname === '/api/data-apps/demo/drafts')
      return json({ slug: 'demo--zs', branch: 'zs' }, 201)
    if (pathname.endsWith('/deploy')) return json({})
    return json({}, 404)
  })
  return calls
}

function mount(
  app: Partial<DataAppDetail>,
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
  below?: ReactNode,
) {
  const history = createMemoryHistory({ initialEntries: ['/apps/detail/demo'] })
  const api = createApiClient('csrf', 'http://localhost')
  const root = createRootRoute()
  const detail = createRoute({
    getParentRoute: () => root,
    path: '/apps/detail/$slug',
    validateSearch: (search: Record<string, unknown>) => ({
      file: typeof search.file === 'string' ? search.file : undefined,
    }),
    component: function Page() {
      const { slug } = detail.useParams()
      return (
        <QueryClientProvider client={client}>
          <p>Page of {slug}</p>
          <CodeSection
            key={slug}
            api={api}
            app={{ slug, can_edit: true, repo_mode: 'internal', ...app } as DataAppDetail}
            below={below}
          />
        </QueryClientProvider>
      )
    },
  })
  const router = createRouter({ routeTree: root.addChildren([detail]), history })
  render(<RouterProvider router={router} />)
  return router
}

afterEach(() => vi.unstubAllGlobals())

describe('CodeSection', () => {
  it('shows No code yet with the push access at once on an app without code', async () => {
    vi.stubGlobal('fetch', async () => json({ detail: 'ref_not_found' }, 404))
    mount({}, undefined, <p>Push access</p>)
    expect(await screen.findByText(/^No code yet/)).toBeTruthy()
    expect(screen.getByText('Push access')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Open the code' })).toBeNull()
  })

  it('moves to the new draft with the same file open after the first save on a live app', async () => {
    const calls = stubServer()
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(DETAIL_QUERY_KEY('demo--zs'), { slug: 'demo--zs', state: 'stopped' })
    const router = mount({}, client)
    await userEvent.click(await screen.findByRole('button', { name: 'Open the code' }))
    const editor = await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    await userEvent.type(editor, 'y')
    await userEvent.keyboard('{Meta>}s{/Meta}')
    await waitFor(() => expect(router.state.location.pathname).toBe('/apps/detail/demo--zs'))
    expect(router.state.location.search).toEqual({ file: 'public/app.js' })
    expect(await screen.findByText('Page of demo--zs')).toBeTruthy()
    expect(calls).toContain('POST /api/data-apps/demo--zs/deploy')
    await waitFor(() =>
      expect(client.getQueryState(DETAIL_QUERY_KEY('demo--zs'))?.isInvalidated).toBe(true),
    )
  })

  it('points the person on the live app at their own draft and saves into it', async () => {
    const calls = stubServer()
    const router = mount({
      drafts: [
        { id: 'd0', slug: 'demo--jana', branch: 'jana', state: 'ready', url: '/x' },
        { id: 'd1', slug: 'demo--draft', branch: 'draft', state: 'ready', url: '/x' },
      ],
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Open the code' }))
    const link = await screen.findByRole('link', { name: 'Open your draft' })
    expect(link.getAttribute('href')).toContain('/apps/detail/demo--draft')
    expect(screen.getByText('You have a draft of this app: demo--draft')).toBeTruthy()
    const editor = await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    await userEvent.type(editor, 'y')
    await userEvent.keyboard('{Meta>}s{/Meta}')
    await waitFor(() => expect(router.state.location.pathname).toBe('/apps/detail/demo--draft'))
    expect(calls).toContain('POST /api/data-apps/demo--draft/code/commit')
    expect(calls.some((call) => call.endsWith('/drafts') || call.endsWith('/deploy'))).toBe(false)
  })

  it('checks a file action started on live against the live tree, not the draft head', async () => {
    stubServer()
    const inner = globalThis.fetch
    const bases: string[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(input instanceof Request ? input.url : String(input), 'http://localhost')
      const request = input instanceof Request ? input : new Request(url, init)
      const { pathname } = url
      if (pathname === '/api/data-apps/demo--draft/code/tree')
        return json({ ...TREE, ref: 'draft', sha: 'e'.repeat(40) })
      if (pathname.endsWith('/code/commit')) {
        const form = await request.formData()
        bases.push((JSON.parse(String(form.get('manifest'))) as { base: string }).base)
        return json({ sha: 'c'.repeat(40), reload: 'none' })
      }
      return inner(input, init)
    })
    mount({
      drafts: [{ id: 'd1', slug: 'demo--draft', branch: 'draft', state: 'ready', url: '/x' }],
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Open the code' }))
    await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    await userEvent.click(screen.getByRole('button', { name: 'Actions for public/app.js' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    await userEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }),
    )
    await waitFor(() => expect(bases).toEqual(['a'.repeat(40)]))
  })
})
