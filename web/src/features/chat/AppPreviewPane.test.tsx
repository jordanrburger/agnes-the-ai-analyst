import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect, useRef, type ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { chatApi } from './api'
import { AppPreviewPane } from './AppPreviewPane'
import { type AppPreview, useAppPreview } from './useAppPreview'
import { useSidePane } from './useSidePane'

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
    <>
      <div role="textbox" aria-label={ariaLabel} aria-readonly={readOnly ? 'true' : 'false'}>
        {value.split('\n').map((line, index) => (
          <div key={index} className="cm-line">
            {line}
          </div>
        ))}
      </div>
      <textarea
        aria-label={`Type into ${ariaLabel}`}
        value={value}
        readOnly={readOnly}
        onChange={(event) => onChange?.(event.target.value)}
      />
    </>
  ),
}))

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })

const LIMITS = {
  open_max_bytes: 524288,
  upload_max_file_bytes: 5242880,
  upload_max_bytes: 26214400,
  upload_max_files: 500,
}

const DRAFT = {
  slug: 'demo--zs',
  is_draft: true,
  parent_slug: 'demo',
  can_edit: true,
  repo_mode: 'internal',
  state: 'running',
  url: '/apps/demo--zs/',
  last_deploy_at: null,
}

interface Extra {
  behind?: unknown
  handle?: (pathname: string, request: Request) => Promise<Response | undefined>
}

function stubServer(extra: Extra = {}) {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(
      typeof input === 'string' ? new URL(input, 'http://localhost') : input,
      init,
    )
    const { pathname, searchParams } = new URL(request.url)
    const handled = await extra.handle?.(pathname, request.clone())
    if (handled) return handled
    if (pathname.endsWith('/code/tree'))
      return json({
        ref: searchParams.get('ref') ?? 'draft',
        sha: searchParams.get('ref') === 'main' ? 'm1' : 'h1',
        base_sha: 'b1',
        truncated: false,
        limits: LIMITS,
        entries: [{ path: 'public/app.js', size: 30, binary: false, status: 'M' }],
      })
    if (pathname.endsWith('/code/file'))
      return json({
        path: 'public/app.js',
        sha: 'f1',
        size: 30,
        binary: false,
        too_large: false,
        text: 'let a = 1\nlet b = 2\nlet c = 3\nlet d = 4\n',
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
        behind: extra.behind ?? null,
      })
    if (pathname === '/api/data-apps/demo--zs') return json(DRAFT)
    if (pathname === '/api/data-apps/demo')
      return json({
        ...DRAFT,
        slug: 'demo',
        is_draft: false,
        parent_slug: null,
        last_deploy_at: new Date().toISOString(),
      })
    return json({}, 404)
  })
}

const previewOf = (): AppPreview => ({
  state: {
    slug: 'demo--zs',
    url: '/apps/demo--zs/',
    href: '/apps/demo--zs/',
    error: null,
    reload: 0,
  },
  paneErrored: new Set(),
  onFrame: () => undefined,
  close: () => undefined,
  open: () => undefined,
  refresh: () => undefined,
})

function mount(
  turnInFlight = false,
  onAsk: (ctx: unknown) => void = () => undefined,
  onSendToAgnes: (text: string) => void = () => undefined,
  preview: AppPreview = previewOf(),
  extra?: Extra,
) {
  stubServer(extra)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <AppPreviewPane
        preview={preview}
        api={createApiClient('csrf', 'http://localhost')}
        turnInFlight={turnInFlight}
        onAsk={onAsk}
        onSendToAgnes={onSendToAgnes}
      />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function OpenedFromChat({ slug }: { slug: string }): ReactNode {
  const api = createApiClient('csrf', 'http://localhost')
  const preview = useAppPreview(chatApi(api), 'chat_demo', useSidePane())
  const opened = useRef(false)
  useEffect(() => {
    if (opened.current) return
    opened.current = true
    preview.open(slug, `/apps/${slug}/`)
  }, [preview, slug])
  return (
    <AppPreviewPane
      preview={preview}
      api={api}
      turnInFlight={false}
      onAsk={() => undefined}
      onSendToAgnes={() => undefined}
    />
  )
}

describe('AppPreviewPane tabs', () => {
  it('reads no code until Code opens, then shows the change count', async () => {
    const reads: string[] = []
    mount(false, undefined, undefined, undefined, {
      handle: async (pathname) => {
        if (pathname.includes('/code/')) reads.push(pathname)
        return undefined
      },
    })
    expect(await screen.findByRole('radio', { name: 'Code' })).toBeTruthy()
    expect(screen.getByRole('radio', { name: 'Preview' })).toBeTruthy()
    expect(await screen.findByText(/Live, deployed/)).toBeTruthy()
    expect(reads).toEqual([])
    await userEvent.click(screen.getByRole('radio', { name: 'Code' }))
    expect(await screen.findByRole('img', { name: '1 changed file' })).toBeTruthy()
    expect((await screen.findAllByText('Unpublished changes')).length).toBeGreaterThan(0)
  })

  it('makes the editor read-only while a turn runs', async () => {
    mount(true)
    await userEvent.click(await screen.findByRole('radio', { name: 'Code' }))
    const editor = await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    expect(editor.getAttribute('aria-readonly')).toBe('true')
    expect(
      screen.getByText('Agnes is working on the app. You can edit again when she finishes.'),
    ).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Full screen' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Full screen' }).getAttribute('aria-disabled')).toBe(
      'true',
    )
  })

  it('restarts the preview after a turn in which Agnes changed files', async () => {
    let head = 'h0'
    let trees = 0
    stubServer({
      handle: async (pathname) => {
        if (!pathname.endsWith('/code/tree')) return undefined
        trees += 1
        return json({
          ref: 'draft',
          sha: head,
          base_sha: 'b1',
          truncated: false,
          limits: LIMITS,
          entries: [],
        })
      },
    })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const api = createApiClient('csrf', 'http://localhost')
    const pane = (turnInFlight: boolean) => (
      <QueryClientProvider client={client}>
        <AppPreviewPane
          preview={previewOf()}
          api={api}
          turnInFlight={turnInFlight}
          onAsk={() => undefined}
          onSendToAgnes={() => undefined}
        />
      </QueryClientProvider>
    )
    const view = render(pane(true))
    await waitFor(() => expect(trees).toBeGreaterThan(0))
    head = 'h2'
    view.rerender(pane(false))
    expect(await screen.findByText('Restarting the draft')).toBeTruthy()
  })

  it('previews the new draft on this origin after the first save, also when the app has its own address', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const grants: string[] = []
    const live = {
      ...DRAFT,
      slug: 'demo',
      is_draft: false,
      parent_slug: null,
      url: 'https://demo.apps.example.com/',
      last_deploy_at: new Date().toISOString(),
      drafts: [],
    }
    stubServer({
      handle: async (pathname, request) => {
        const grant = /^\/api\/data-apps\/([^/]+)\/preview-grant$/.exec(pathname)
        if (grant && request.method === 'POST') {
          grants.push(decodeURIComponent(grant[1] ?? ''))
          return json({})
        }
        if (pathname === '/api/data-apps/demo') return json(live)
        if (pathname === '/api/data-apps/demo/drafts' && request.method === 'POST')
          return json({ slug: 'demo--zs', branch: 'zs' }, 201)
        if (pathname === '/api/data-apps/demo--zs')
          return json({ ...DRAFT, url: 'https://demo--zs.apps.example.com/' })
        if (pathname.endsWith('/deploy')) return json({})
        if (pathname.endsWith('/code/commit')) return json({ sha: 'c'.repeat(40), reload: 'none' })
        return undefined
      },
    })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <OpenedFromChat slug="demo" />
      </QueryClientProvider>,
    )
    const frame = () => {
      const src = screen.getByTitle('App preview').getAttribute('src') ?? ''
      return `${new URL(src).origin === window.location.origin ? '' : 'elsewhere:'}${new URL(src).pathname}`
    }
    await waitFor(() => expect(frame()).toBe('/apps/demo/'))
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    await user.click(screen.getByRole('radio', { name: 'Code' }))
    await user.type(await screen.findByLabelText('Type into Code of public/app.js'), 'y')
    await user.keyboard('{Meta>}s{/Meta}')
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3500)
    })
    await waitFor(() => expect(frame()).toBe('/apps/demo--zs/'))
    expect(grants).toEqual(['demo', 'demo--zs'])
  })

  it('attaches selected lines as a code ask', async () => {
    const onAsk = vi.fn()
    mount(false, onAsk)
    await userEvent.click(await screen.findByRole('radio', { name: 'Code' }))
    const editor = await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    const lines = editor.querySelectorAll('.cm-line')
    const range = document.createRange()
    range.setStart(lines[1]?.firstChild as Node, 0)
    range.setEnd(lines[2]?.firstChild as Node, 9)
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)
    vi.spyOn(Selection.prototype, 'toString').mockReturnValue('let b = 2\nlet c = 3')
    await act(async () => {
      document.dispatchEvent(new Event('selectionchange'))
    })
    const ask = await screen.findByRole('button', { name: 'Add to Agnes context' })
    fireEvent.click(ask)
    await waitFor(() => expect(onAsk).toHaveBeenCalledTimes(1))
    const context = onAsk.mock.calls[0]?.[0] as { kind: string; id: string; label: string }
    expect(context.kind).toBe('code')
    expect(context.id).toBe('demo--zs@h1:public/app.js#L2-L3')
    expect(context.label).toBe('public/app.js · lines 2–3')
  })

  const BEHIND = {
    count: 2,
    deployed_at: new Date().toISOString(),
    deployed_by: 'Bob',
    live_sha: 'm1',
    commits: [],
  }

  it('blocks publish while the draft is behind and updates on click', async () => {
    const posted: unknown[] = []
    mount(false, undefined, undefined, undefined, {
      behind: BEHIND,
      handle: async (pathname, request) => {
        if (pathname.endsWith('/code/update')) {
          posted.push(await request.json())
          return json({ sha: 'h2', merged: [], reload: 'none' })
        }
        return undefined
      },
    })
    await userEvent.click(await screen.findByRole('radio', { name: 'Code' }))
    expect(await screen.findAllByText('Draft is behind live')).not.toHaveLength(0)
    expect(
      await screen.findByText(/Live changed after this draft started. Bob published 2 commits/),
    ).toBeTruthy()
    const publish = await screen.findByRole('button', { name: 'Publish' })
    expect(publish.getAttribute('aria-disabled') ?? String(publish.hasAttribute('disabled'))).toBe(
      'true',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Update draft from live' }))
    await waitFor(() => expect(posted).toHaveLength(1))
    expect(posted[0]).toEqual({ base: 'h1', main: 'm1', resolutions: {} })
  })

  it('shows conflicts and writes the merge after Keep mine', async () => {
    const posted: unknown[] = []
    const send = vi.fn()
    mount(false, undefined, send, undefined, {
      behind: BEHIND,
      handle: async (pathname, request) => {
        if (!pathname.endsWith('/code/update')) return undefined
        const body = (await request.json()) as { resolutions: Record<string, unknown> }
        posted.push(body)
        if (Object.keys(body.resolutions).length)
          return json({ sha: 'h2', merged: ['a.js'], reload: 'none' })
        return json(
          {
            detail: 'update_conflicts',
            conflicts: [
              {
                path: 'public/app.js',
                kind: 'content',
                base: 'let a = 1\n',
                mine: 'let a = 2\n',
                live: 'let a = 3\n',
              },
            ],
            merged: ['a.js'],
          },
          409,
        )
      },
    })
    await userEvent.click(await screen.findByRole('radio', { name: 'Code' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Update draft from live' }))
    expect(
      await screen.findByText(/1 file needs a decision. 1 file merges by themselves/),
    ).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Ask Agnes to resolve' }))
    expect(send).toHaveBeenCalledWith(
      'Merge live into draft demo--zs and resolve the conflicts in public/app.js; keep both changes where you can.',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Keep mine' }))
    await waitFor(() => expect(posted).toHaveLength(2))
    expect(posted[1]).toEqual({
      base: 'h1',
      main: 'm1',
      resolutions: { 'public/app.js': { take: 'mine' } },
    })
  })

  it('publishes with the expected head and closes the draft preview', async () => {
    const posted: unknown[] = []
    const close = vi.fn()
    mount(
      false,
      undefined,
      undefined,
      { ...previewOf(), close },
      {
        handle: async (pathname, request) => {
          if (!pathname.endsWith('/publish')) return undefined
          posted.push(await request.json())
          return json({ sha: 'h1', deployment_id: 'd1', deploying: false, draft_removed: true })
        },
      },
    )
    await userEvent.click(await screen.findByRole('radio', { name: 'Changes' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Publish' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    await waitFor(() => expect(close).toHaveBeenCalled())
    expect(posted).toEqual([{ expected_head: 'h1' }])
  })

  it('keeps the draft and says so when the app is still starting', async () => {
    const close = vi.fn()
    mount(
      false,
      undefined,
      undefined,
      { ...previewOf(), close },
      {
        handle: async (pathname) =>
          pathname.endsWith('/publish')
            ? json({ sha: 'h1', deployment_id: 'd1', deploying: true, draft_removed: false }, 202)
            : undefined,
      },
    )
    await userEvent.click(await screen.findByRole('radio', { name: 'Changes' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Publish' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    await userEvent.click(await screen.findByRole('radio', { name: 'Code' }))
    expect(
      await screen.findByText(
        'Published. The app is still starting; your draft stays until it serves.',
      ),
    ).toBeTruthy()
    expect(close).not.toHaveBeenCalled()
  })
})
