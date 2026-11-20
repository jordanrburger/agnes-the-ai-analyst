import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { DataAppDetail } from '../data-app-detail/types'
import { CodeWorkspace } from './CodeWorkspace'
import { useCodeSession } from './useCodeSession'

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

function Harness({ view }: { view: 'code' | 'changes' }) {
  const app = { slug: 'demo', is_draft: true } as DataAppDetail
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

function mount(view: 'code' | 'changes') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <Harness view={view} />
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
})
