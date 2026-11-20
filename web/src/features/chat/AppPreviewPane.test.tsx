import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { AppPreviewPane } from './AppPreviewPane'
import type { AppPreview } from './useAppPreview'

vi.mock('@keboola/design/editors', () => ({
  CodeEditor: ({
    value,
    readOnly,
    ariaLabel,
  }: {
    value: string
    readOnly?: boolean
    ariaLabel?: string
  }) => (
    <div role="textbox" aria-label={ariaLabel} aria-readonly={readOnly ? 'true' : 'false'}>
      {value.split('\n').map((line, index) => (
        <div key={index} className="cm-line">
          {line}
        </div>
      ))}
    </div>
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

function stubServer() {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const { pathname } = new URL(new Request(input, init).url)
    if (pathname.endsWith('/code/tree'))
      return json({
        ref: 'draft',
        sha: 'h1',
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
        behind: null,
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

function mount(turnInFlight = false, onAsk: (ctx: unknown) => void = () => undefined) {
  stubServer()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <AppPreviewPane
        preview={previewOf()}
        api={createApiClient('csrf', 'http://localhost')}
        turnInFlight={turnInFlight}
        onAsk={onAsk}
      />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('AppPreviewPane tabs', () => {
  it('shows Preview, Code and Changes tabs with the change count', async () => {
    mount()
    expect(await screen.findByRole('radio', { name: 'Code' })).toBeTruthy()
    expect(screen.getByRole('radio', { name: 'Preview' })).toBeTruthy()
    expect(await screen.findByRole('img', { name: '1 changed file' })).toBeTruthy()
    expect(await screen.findByText('Unpublished changes')).toBeTruthy()
    expect(await screen.findByText(/Live, deployed/)).toBeTruthy()
  })

  it('makes the editor read-only while a turn runs', async () => {
    mount(true)
    await userEvent.click(await screen.findByRole('radio', { name: 'Code' }))
    const editor = await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    expect(editor.getAttribute('aria-readonly')).toBe('true')
    expect(
      screen.getByText('Agnes is working on the app. You can edit again when she finishes.'),
    ).toBeTruthy()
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
    const ask = await screen.findByRole('button', { name: 'Ask Agnes' })
    fireEvent.click(ask)
    await waitFor(() => expect(onAsk).toHaveBeenCalledTimes(1))
    const context = onAsk.mock.calls[0]?.[0] as { kind: string; id: string; label: string }
    expect(context.kind).toBe('code')
    expect(context.id).toBe('demo--zs@h1:public/app.js#L2-L3')
    expect(context.label).toBe('public/app.js · lines 2–3')
  })
})
