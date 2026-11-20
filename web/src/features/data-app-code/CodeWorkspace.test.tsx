import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { DataAppDetail } from '../data-app-detail/types'
import { CodeWorkspace } from './CodeWorkspace'
import { useCodeSession } from './useCodeSession'

vi.mock('@keboola/design/editors', () => ({
  CodeEditor: ({
    value,
    onChange,
    readOnly,
    ariaLabel,
  }: {
    value: string
    onChange?: (next: string) => void
    readOnly?: boolean
    ariaLabel?: string
  }) => (
    <textarea
      aria-label={ariaLabel}
      aria-readonly={readOnly ? 'true' : 'false'}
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

function stubServer(tree: unknown) {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const { pathname } = new URL(new Request(input, init).url)
    if (pathname.endsWith('/code/tree')) return json(tree)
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
        base_sha: 'b1',
        head_sha: 'h1',
        files: [
          {
            path: 'public/app.js',
            status: 'M',
            added: 1,
            removed: 0,
            binary: false,
            old_path: null,
            authors: ['Ann'],
            agent: false,
          },
        ],
        commits: [],
        undeployed_main: [],
        behind: null,
      })
    return json({}, 404)
  })
}

function Harness({ view, canEdit = false }: { view: 'code' | 'changes'; canEdit?: boolean }) {
  const app = {
    slug: 'demo',
    is_draft: true,
    can_edit: canEdit,
    repo_mode: 'internal',
  } as DataAppDetail
  const session = useCodeSession({
    api: createApiClient('csrf', 'http://localhost'),
    app,
    slug: 'demo',
  })
  const [current, setCurrent] = useState(view)
  return (
    <CodeWorkspace session={session} view={current} isDraft onOpenFile={() => setCurrent('code')} />
  )
}

function mount(view: 'code' | 'changes', canEdit = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <Harness view={view} canEdit={canEdit} />
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('CodeWorkspace', () => {
  it('opens public/app.js read-only for a viewer and lists the draft changes', async () => {
    stubServer({
      ref: 'draft',
      sha: 'h1',
      base_sha: 'b1',
      truncated: false,
      limits: LIMITS,
      entries: [{ path: 'public/app.js', size: 12, binary: false, status: 'M' }],
    })
    const first = mount('code')
    const editor = await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    expect(editor.getAttribute('aria-readonly')).toBe('true')
    first.unmount()
    mount('changes')
    expect(await screen.findByText('1 file changed since the draft started')).toBeTruthy()
    expect(await screen.findByText('public/app.js')).toBeTruthy()
  })

  it('says the tree was cut when truncated', async () => {
    stubServer({
      ref: 'live',
      sha: 'h1',
      base_sha: null,
      truncated: true,
      limits: LIMITS,
      entries: Array.from({ length: 5000 }, (_, i) => ({
        path: `src/f${i}.js`,
        size: 1,
        binary: false,
        status: null,
      })),
    })
    mount('code')
    expect(await screen.findByText('Showing the first 5,000 files')).toBeTruthy()
  })

  const TREE = {
    ref: 'draft',
    sha: 'a'.repeat(40),
    base_sha: 'b'.repeat(40),
    truncated: false,
    limits: LIMITS,
    entries: [{ path: 'public/app.js', size: 12, binary: false, status: null }],
  }

  it('saves an edit as one commit and clears the unsaved mark', async () => {
    stubServer(TREE)
    const inner = globalThis.fetch
    const commits: { manifest: unknown; part: string }[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const request = new Request(new URL(String(input), 'http://localhost'), init)
      if (new URL(request.url).pathname.endsWith('/code/commit')) {
        const form = await request.formData()
        commits.push({
          manifest: JSON.parse(String(form.get('manifest'))),
          part: await (form.get('p0') as File).text(),
        })
        return json({ sha: 'c'.repeat(40), reload: 'hot' })
      }
      return inner(input, init)
    })
    mount('code', true)
    const editor = await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    await userEvent.type(editor, 'y')
    expect(await screen.findByText('Unsaved changes ⌘S')).toBeTruthy()
    await userEvent.keyboard('{Meta>}s{/Meta}')
    await waitFor(() => expect(commits).toHaveLength(1))
    expect(commits[0]?.manifest).toEqual({
      base: 'a'.repeat(40),
      message: null,
      ops: [{ op: 'put', path: 'public/app.js', part: 'p0' }],
    })
    expect(commits[0]?.part).toContain('let x = 1')
    await waitFor(() => expect(screen.queryByText('Unsaved changes ⌘S')).toBeNull())
  })

  it('shows the conflict note on 409 stale_base', async () => {
    stubServer(TREE)
    const inner = globalThis.fetch
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith('/code/commit'))
        return json({ detail: 'stale_base', paths: ['public/app.js'] }, 409)
      return inner(input, init)
    })
    mount('code', true)
    const editor = await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    await userEvent.type(editor, 'y')
    await userEvent.keyboard('{Meta>}s{/Meta}')
    expect(
      await screen.findByText(/Someone changed public\/app\.js after you opened it/),
    ).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Reload' })).toBeTruthy()
  })

  it('says the draft is gone when the tree answers 404', async () => {
    vi.stubGlobal('fetch', async () => json({ detail: 'not_found' }, 404))
    mount('code')
    expect(await screen.findByText('This draft was published or removed')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Show live' })).toBeTruthy()
  })
})
