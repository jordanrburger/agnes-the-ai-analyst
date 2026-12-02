import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { DataAppDetailTestProviders } from '../../features/data-app-detail/testProviders'
import { createAppRouter } from '../../router'
import { codePageHref } from '../../features/data-app-code/FullScreenLink'

vi.mock('@keboola/design/editors', () => ({
  CodeEditor: ({ value, ariaLabel }: { value: string; ariaLabel?: string }) => (
    <textarea aria-label={ariaLabel} value={value} readOnly />
  ),
}))

const PATH = '/apps/detail/demo--draft/code'

const LIMITS = {
  open_max_bytes: 524288,
  upload_max_file_bytes: 5242880,
  upload_max_bytes: 26214400,
  upload_max_files: 500,
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function stubServer(file: string) {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const { pathname, searchParams } = new URL(new Request(input, init).url)
    if (pathname === '/api/data-apps/demo--draft')
      return json({
        slug: 'demo--draft',
        name: 'Sales dashboard (draft)',
        parent_slug: 'demo',
        is_draft: true,
        draft_branch: 'draft',
        can_edit: true,
        repo_mode: 'internal',
        state: 'running',
        kind: 'hosted',
        owner_user_id: 'u1',
        data_package_ids: [],
        reachable: false,
      })
    if (pathname === '/api/data-apps/demo') return json({ slug: 'demo', drafts: [] })
    if (pathname.endsWith('/deployments')) return json({ count: 0, deployments: [] })
    if (pathname.endsWith('/code/tree'))
      return json({
        ref: 'draft',
        sha: 'a'.repeat(40),
        base_sha: 'b'.repeat(40),
        truncated: false,
        limits: LIMITS,
        entries: [
          { path: 'public/app.js', size: 12, binary: false, status: null },
          { path: file, size: 20, binary: false, status: 'M' },
        ],
      })
    if (pathname.endsWith('/code/file') && searchParams.get('path') === file)
      return json({
        path: file,
        sha: 'a'.repeat(40),
        size: 20,
        binary: false,
        too_large: false,
        text: 'print("hello")\n',
      })
    if (pathname.endsWith('/code/changes'))
      return json({
        base_sha: 'b'.repeat(40),
        head_sha: 'a'.repeat(40),
        files: [
          {
            path: file,
            status: 'M',
            added: 1,
            removed: 0,
            binary: false,
            old_path: null,
            authors: ['Ada'],
            agent: false,
          },
        ],
        commits: [],
        undeployed_main: [],
        behind: null,
      })
    return json({ detail: `unhandled ${pathname}` }, 500)
  })
}

function mount(path: string) {
  const bootstrap: Bootstrap = {
    user: { id: 'u1', email: 'ada@example.com', name: 'Ada', is_admin: false, can_chat: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path,
    routes: [
      { path: '/apps/detail/{slug}/code', spa: true },
      { path: '/apps/detail/{slug}', spa: true },
    ],
    switches: { plugins_destination: false },
  }
  const api = createApiClient('csrf-test', 'http://localhost')
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <DataAppDetailTestProviders>
        <RouterProvider router={router} />
      </DataAppDetailTestProviders>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('app code on the whole screen', () => {
  it.each([
    ['server.py', `${PATH}?file=server.py`],
    ['[2025]', `${PATH}?file=%5B2025%5D`],
    ['[2025]', `${PATH}?file=%22%5B2025%5D%22`],
    [' "[2025]"', `${PATH}?file=%20%22%5B2025%5D%22`],
    ['"[2025]"', codePageHref('demo--draft', '"[2025]"')],
  ])('opens %s from a shared link and carries it back to the app', async (file, path) => {
    const editorName = `Code of ${file.trim()}`
    stubServer(file)
    mount(path)
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: editorName })).toHaveValue('print("hello")\n'),
    )
    expect(screen.getByRole('link', { name: 'Sales dashboard (draft)' })).toBeTruthy()
    expect(await screen.findByRole('button', { name: 'Publish' })).toBeTruthy()
    expect(screen.getByText('public')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Changes' }))
    const panel = await screen.findByRole('complementary', { name: 'Changes' })
    expect(within(panel).getByText(file.trim())).toBeTruthy()
    await userEvent.click(screen.getByRole('link', { name: 'Exit full screen' }))
    expect(await screen.findByRole('button', { name: 'Hide code' })).toBeTruthy()
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: editorName })).toHaveValue('print("hello")\n'),
    )
  })
})
