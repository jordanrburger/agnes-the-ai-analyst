import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { DataAppDetail } from '../data-app-detail/types'
import { CodeWorkspace } from './CodeWorkspace'
import { PublishControl } from './PublishDialog'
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

function stubServer(tree: unknown, text = 'let x = 1\n') {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const { pathname, searchParams } = new URL(new Request(input, init).url)
    if (pathname.endsWith('/code/tree')) return json(tree)
    if (pathname.endsWith('/code/file'))
      return json({
        path: 'public/app.js',
        sha: searchParams.get('ref') ?? 'f1',
        size: 12,
        binary: false,
        too_large: false,
        text,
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

function mount(
  view: 'code' | 'changes',
  canEdit = false,
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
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
        return json({ sha: 'c'.repeat(40), reload: 'none' })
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

  it('saves against the version the file was opened at after the head moved', async () => {
    let tree = TREE
    stubServer(tree)
    const inner = globalThis.fetch
    const bases: string[] = []
    const opened: string[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(input instanceof Request ? input.url : String(input), 'http://localhost')
      const request = input instanceof Request ? input : new Request(url, init)
      if (url.pathname.endsWith('/code/tree')) return json(tree)
      if (url.pathname.endsWith('/code/file')) opened.push(url.searchParams.get('ref') ?? '')
      if (url.pathname.endsWith('/code/commit')) {
        const form = await request.formData()
        bases.push((JSON.parse(String(form.get('manifest'))) as { base: string }).base)
        return json({ detail: 'stale_base', paths: ['public/app.js'] }, 409)
      }
      return inner(input, init)
    })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    mount('code', true, client)
    const editor = await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    await userEvent.type(editor, 'y')
    tree = { ...TREE, sha: 'd'.repeat(40) }
    await client.invalidateQueries({ queryKey: ['data-app-code'] })
    await waitFor(() => expect(opened).toContain('d'.repeat(40)))
    await userEvent.keyboard('{Meta>}s{/Meta}')
    await waitFor(() => expect(bases).toEqual(['a'.repeat(40)]))
    expect(
      await screen.findByText(/Someone changed public\/app\.js after you opened it/),
    ).toBeTruthy()
  })

  it('keeps the edits of files that did not conflict when Reload drops the conflicting one', async () => {
    const head = 'e'.repeat(40)
    const tree = {
      ...TREE,
      entries: [
        { path: 'a.js', size: 5, binary: false, status: null },
        { path: 'b.js', size: 5, binary: false, status: null },
      ],
    }
    const bases: string[] = []
    const puts: string[][] = []
    let conflicted = false
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(input instanceof Request ? input.url : String(input), 'http://localhost')
      const request = input instanceof Request ? input : new Request(url, init)
      if (url.pathname.endsWith('/code/tree'))
        return json(conflicted ? { ...tree, sha: head } : tree)
      if (url.pathname.endsWith('/code/file')) {
        const path = url.searchParams.get('path') ?? ''
        return json({
          path,
          sha: url.searchParams.get('ref') ?? 'f1',
          size: 5,
          binary: false,
          too_large: false,
          text: `${path} v1\n`,
        })
      }
      if (url.pathname.endsWith('/code/changes'))
        return json({
          base_sha: 'b1',
          head_sha: head,
          files: [
            {
              path: 'b.js',
              status: 'M',
              added: 1,
              removed: 0,
              binary: false,
              old_path: null,
              authors: [],
              agent: false,
            },
          ],
          commits: [],
          undeployed_main: [],
          behind: null,
        })
      if (url.pathname.endsWith('/code/commit')) {
        const form = await request.formData()
        const manifest = JSON.parse(String(form.get('manifest'))) as {
          base: string
          ops: { path: string }[]
        }
        bases.push(manifest.base)
        puts.push(manifest.ops.map((op) => op.path))
        if (!conflicted) {
          conflicted = true
          return json({ detail: 'stale_base', paths: ['b.js'] }, 409)
        }
        return json({ sha: 'c'.repeat(40), reload: 'none' })
      }
      return json({}, 404)
    })
    mount('code', true)
    const editorA = await screen.findByRole('textbox', { name: 'Code of a.js' })
    fireEvent.change(editorA, { target: { value: 'a mine\n' } })
    await userEvent.click(screen.getByText('b.js'))
    const editorB = await screen.findByRole('textbox', { name: 'Code of b.js' })
    fireEvent.change(editorB, { target: { value: 'b mine\n' } })
    await userEvent.click(screen.getByRole('button', { name: /^Save/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Reload' }))
    await userEvent.click(screen.getByText('a.js'))
    expect(
      ((await screen.findByRole('textbox', { name: 'Code of a.js' })) as HTMLTextAreaElement).value,
    ).toBe('a mine\n')
    await userEvent.click(screen.getByRole('button', { name: /^Save/ }))
    await waitFor(() => expect(puts).toHaveLength(2))
    expect(puts[1]).toEqual(['a.js'])
    expect(bases[1]).toBe(head)
  })

  it('saves a CRLF file with CRLF line endings and no added final newline', async () => {
    stubServer(TREE, 'let x = 1\r\nlet y = 2')
    const commits = recordCommits()
    mount('code', true)
    const editor = await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    fireEvent.change(editor, { target: { value: 'let x = 1\nlet y = 3' } })
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(commits).toHaveLength(1))
    expect(commits[0]?.parts.p0).toBe('let x = 1\r\nlet y = 3')
  })

  function recordCommits() {
    const inner = globalThis.fetch
    const commits: { manifest: { ops: unknown[] }; parts: Record<string, string> }[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const request = new Request(new URL(String(input), 'http://localhost'), init)
      if (new URL(request.url).pathname.endsWith('/code/commit')) {
        const form = await request.formData()
        const parts: Record<string, string> = {}
        for (const [key, value] of form.entries())
          if (key !== 'manifest') parts[key] = await (value as File).text()
        commits.push({ manifest: JSON.parse(String(form.get('manifest'))), parts })
        return json({ sha: 'c'.repeat(40), reload: 'none' })
      }
      return inner(input, init)
    })
    return commits
  }

  it('adds a dropped folder as one commit', async () => {
    stubServer(TREE)
    const commits = recordCommits()
    mount('code', true)
    await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    const file = (name: string, text: string) => ({
      isFile: true,
      isDirectory: false,
      name,
      file: (done: (f: File) => void) => done(new File([text], name)),
    })
    const folder = {
      isFile: false,
      isDirectory: true,
      name: 'kit',
      createReader: () => {
        let sent = false
        return {
          readEntries: (done: (e: unknown[]) => void) => {
            done(sent ? [] : [file('logo.svg', '<svg/>'), file('.env', 'S=1')])
            sent = true
          },
        }
      },
    }
    const tree = screen.getByRole('tree')
    fireEvent.drop(tree, {
      dataTransfer: {
        types: ['Files'],
        files: [],
        items: [{ kind: 'file', webkitGetAsEntry: () => folder }],
      },
    })
    expect(await screen.findByText('kit/logo.svg')).toBeTruthy()
    expect(screen.getByText('Put secrets in Variables & secrets, not in code')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Add 1 file' }))
    await waitFor(() => expect(commits).toHaveLength(1))
    expect(commits[0]?.manifest.ops).toEqual([{ op: 'put', path: 'kit/logo.svg', part: 'p0' }])
    expect(commits[0]?.parts.p0).toBe('<svg/>')
  })

  it('deletes a folder after confirming', async () => {
    stubServer({
      ...TREE,
      entries: [
        { path: 'public/app.js', size: 12, binary: false, status: null },
        { path: 'public/a.css', size: 1, binary: false, status: null },
        { path: 'main.py', size: 1, binary: false, status: null },
      ],
    })
    const commits = recordCommits()
    mount('code', true)
    await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    await userEvent.click(screen.getByRole('button', { name: 'Actions for public' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Delete public/?')).toBeTruthy()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(commits).toHaveLength(1))
    expect(commits[0]?.manifest.ops).toEqual([
      { op: 'delete', path: 'public/app.js' },
      { op: 'delete', path: 'public/a.css' },
    ])
  })

  it('refuses to rename a file that has unsaved edits and says why', async () => {
    stubServer(TREE)
    const commits = recordCommits()
    mount('code', true)
    const editor = await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    fireEvent.change(editor, { target: { value: 'let x = 2\n' } })
    await userEvent.click(screen.getByRole('button', { name: 'Actions for public/app.js' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Rename or move' }))
    const dialog = await screen.findByRole('dialog')
    const input = within(dialog).getByRole('textbox', { name: 'File path' })
    await userEvent.clear(input)
    await userEvent.type(input, 'public/main.js{Enter}')
    expect(
      within(dialog).getByText('Save or discard your edits to public/app.js first.'),
    ).toBeTruthy()
    expect(commits).toHaveLength(0)
  })

  it('says the draft is gone when the tree answers 404', async () => {
    vi.stubGlobal('fetch', async () => json({ detail: 'not_found' }, 404))
    mount('code')
    expect(await screen.findByText('This draft was published or removed')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Show live' })).toBeTruthy()
  })

  it('publishes the newer head after a publish kept the draft', async () => {
    let head = 'a'.repeat(40)
    const sent: string[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(input instanceof Request ? input.url : String(input), 'http://localhost')
      const request = input instanceof Request ? input : new Request(url, init)
      if (url.pathname === '/api/data-apps/demo') return json({ slug: 'demo', drafts: [] })
      if (url.pathname.endsWith('/code/tree')) return json({ ...TREE, sha: head })
      if (url.pathname.endsWith('/code/file'))
        return json({
          path: 'public/app.js',
          sha: head,
          size: 3,
          binary: false,
          too_large: false,
          text: 'hi\n',
        })
      if (url.pathname.endsWith('/code/changes'))
        return json({
          base_sha: 'b1',
          head_sha: head,
          files: [
            {
              path: 'public/app.js',
              status: 'M',
              added: 1,
              removed: 0,
              binary: false,
              old_path: null,
              authors: [],
              agent: false,
            },
          ],
          commits: [],
          undeployed_main: [],
          behind: null,
        })
      if (url.pathname.endsWith('/publish')) {
        sent.push(((await request.json()) as { expected_head: string }).expected_head)
        const kept = sent.length === 1
        if (kept) head = 'e'.repeat(40)
        return json({
          sha: sent.at(-1),
          deployment_id: 'd1',
          draft_removed: !kept,
          draft_has_newer: kept,
        })
      }
      return json({}, 404)
    })
    function PublishHarness() {
      const app = {
        slug: 'demo--me',
        parent_slug: 'demo',
        is_draft: true,
        can_edit: true,
        repo_mode: 'internal',
      } as DataAppDetail
      const session = useCodeSession({
        api: createApiClient('csrf', 'http://localhost'),
        app,
        slug: 'demo--me',
      })
      return (
        <>
          <PublishControl session={session} onPublished={() => undefined} />
          <CodeWorkspace session={session} view="code" isDraft />
        </>
      )
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <PublishHarness />
      </QueryClientProvider>,
    )
    await screen.findByRole('textbox', { name: 'Code of public/app.js' })
    const publish = async () => {
      await userEvent.click(await screen.findByRole('button', { name: 'Publish' }))
      const dialog = await screen.findByRole('dialog')
      await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    }
    await publish()
    await publish()
    expect(sent).toEqual(['a'.repeat(40), 'e'.repeat(40)])
  })

  describe('other drafts', () => {
    const DRAFTS = [
      { id: '1', slug: 'demo--me', branch: 'me', state: 'running', url: '/x' },
      { id: '2', slug: 'demo--ann', branch: 'ann', state: 'running', url: '/y' },
    ]
    const change = (path: string) => ({
      path,
      status: 'M',
      added: 1,
      removed: 0,
      binary: false,
      old_path: null,
      authors: [],
      agent: false,
    })
    const seen: string[] = []

    function stubDrafts() {
      seen.length = 0
      vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(new Request(input, init).url)
        seen.push(`${url.pathname}${url.search}`)
        if (url.pathname === '/api/data-apps/demo') return json({ slug: 'demo', drafts: DRAFTS })
        if (url.pathname.endsWith('/deployments')) return json({ count: 0, deployments: [] })
        if (url.pathname.endsWith('/code/tree')) {
          const ann = url.searchParams.get('ref') === 'demo--ann'
          return json({
            ref: 'draft',
            sha: (url.searchParams.get('ref') ? 'e' : 'a').repeat(40),
            base_sha: 'b'.repeat(40),
            truncated: ann,
            limits: LIMITS,
            entries: ann
              ? [
                  { path: 'AAA.md', size: 3, binary: false, status: null },
                  { path: 'README.md', size: 3, binary: false, status: null },
                  { path: 'public/old.js', size: 3, binary: false, status: 'D' },
                ]
              : [
                  { path: 'README.md', size: 3, binary: false, status: null },
                  { path: 'public/app.js', size: 12, binary: false, status: null },
                  { path: 'public/old.js', size: 3, binary: false, status: null },
                ],
          })
        }
        if (url.pathname.endsWith('/code/file')) {
          const ref = url.searchParams.get('ref')
          return json({
            path: url.searchParams.get('path'),
            sha: ref,
            size: 3,
            binary: false,
            too_large: false,
            text: `${url.searchParams.get('path')} in ${ref === 'e'.repeat(40) ? 'ann' : 'mine'}\n`,
          })
        }
        if (url.pathname.endsWith('/code/changes')) {
          const files = [change('public/app.js')]
          if (url.searchParams.get('head') === 'demo--ann') files.push(change('only-ann.js'))
          return json({
            base_sha: 'b1',
            head_sha: 'h1',
            files,
            commits: [],
            undeployed_main: [],
            behind: null,
          })
        }
        return json({}, 404)
      })
    }

    function DraftHarness({ view }: { view: 'code' | 'changes' }) {
      const app = {
        slug: 'demo--me',
        parent_slug: 'demo',
        is_draft: true,
        can_edit: true,
        repo_mode: 'internal',
      } as DataAppDetail
      const session = useCodeSession({
        api: createApiClient('csrf', 'http://localhost'),
        app,
        slug: 'demo--me',
      })
      return (
        <>
          <button type="button" onClick={() => session.setCompare(`draft:demo--me`)}>
            compare-mine
          </button>
          <output aria-label="session notice">{session.notice ?? ''}</output>
          <CodeWorkspace session={session} view={view} isDraft />
        </>
      )
    }

    function mountDraft(view: 'code' | 'changes') {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      return render(
        <QueryClientProvider client={client}>
          <DraftHarness view={view} />
        </QueryClientProvider>,
      )
    }

    async function switchTo(draft: RegExp | 'back') {
      if (draft === 'back') {
        await userEvent.click(screen.getByRole('button', { name: 'Back to your draft' }))
        await waitFor(() => expect(screen.queryByText(/You are looking at ann's draft/)).toBeNull())
        return
      }
      await userEvent.click(await screen.findByRole('button', { name: 'Switch between drafts' }))
      await userEvent.click(await screen.findByRole('menuitem', { name: draft }))
    }

    async function expectOpen(path: string, text: string) {
      await waitFor(() =>
        expect(
          (screen.getByRole('textbox', { name: `Code of ${path}` }) as HTMLTextAreaElement).value,
        ).toBe(text),
      )
    }

    it('keeps the open file across drafts, also one whose tree listing was cut short', async () => {
      stubDrafts()
      mountDraft('code')
      await expectOpen('README.md', 'README.md in mine\n')
      await switchTo(/ann's draft/)
      await expectOpen('README.md', 'README.md in ann\n')
      await switchTo('back')
      await expectOpen('README.md', 'README.md in mine\n')
      await userEvent.click(screen.getByRole('button', { name: 'public' }))
      await userEvent.click(await screen.findByRole('button', { name: 'app.js' }))
      await expectOpen('public/app.js', 'public/app.js in mine\n')
      const editor = screen.getByRole('textbox', { name: 'Code of public/app.js' })
      expect(screen.getByRole('button', { name: 'Save' })).toBeTruthy()
      expect(editor.getAttribute('aria-readonly')).toBe('false')
      await switchTo(/ann's draft/)
      expect(
        await screen.findByText(
          "You are looking at ann's draft. It is read-only; the preview and Publish stay on your draft.",
        ),
      ).toBeTruthy()
      await waitFor(() =>
        expect(seen.some((u) => u.includes('/code/tree') && u.includes('ref=demo--ann'))).toBe(
          true,
        ),
      )
      await expectOpen('public/app.js', 'public/app.js in ann\n')
      expect(screen.getByRole('status', { name: 'session notice' }).textContent).toBe('')
      expect(screen.queryByRole('button', { name: 'Add to the draft' })).toBeNull()
      expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
      await switchTo('back')
      await expectOpen('public/app.js', 'public/app.js in mine\n')
      await userEvent.click(screen.getByRole('button', { name: 'old.js' }))
      await expectOpen('public/old.js', 'public/old.js in mine\n')
      await switchTo(/ann's draft/)
      await expectOpen('AAA.md', 'AAA.md in ann\n')
      expect(
        seen.some(
          (u) => u.includes('/code/file') && u.includes('old.js') && u.includes('e'.repeat(40)),
        ),
      ).toBe(false)
      expect(screen.getByRole('status', { name: 'session notice' }).textContent).toBe('')
    })

    it('marks a file changed in both drafts', async () => {
      stubDrafts()
      mountDraft('changes')
      await userEvent.click(await screen.findByRole('button', { name: 'Switch between drafts' }))
      await userEvent.click(await screen.findByRole('menuitem', { name: /ann's draft/ }))
      await userEvent.click(await screen.findByRole('button', { name: 'compare-mine' }))
      expect(
        await screen.findByText("2 files differ between your draft and ann's draft"),
      ).toBeTruthy()
      expect(await screen.findByText('Changed in both drafts')).toBeTruthy()
      expect(
        screen.getByText(
          'Whoever publishes second updates their draft first and decides the lines you both changed.',
        ),
      ).toBeTruthy()
    })
  })
})
