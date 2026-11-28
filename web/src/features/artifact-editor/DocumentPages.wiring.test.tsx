import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { EditorPage } from './EditorPage'

async function openTitle(user = userEvent) {
  await user.click(await screen.findByRole('button', { name: /document actions$/i }))
  await user.click(await screen.findByRole('menuitem', { name: 'Rename' }))
  return screen.findByLabelText('Title')
}
import { readPanel, resetPanels, writePanel } from './documentPages'

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  useBlocker: () => ({ status: 'idle' }),
  useRouteContext: () => ({
    bootstrap: {
      instance: { brand: 'Agnes', brand_short: 'Agnes' },
      artifacts: { edit_prompt: 'Edit' },
    },
  }),
}))

const assign = vi.fn()

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const stamp = '2026-01-01T00:00:00Z'

function draft(id: string, title: string, position: number) {
  return { id, title, position, planned_page_id: `ap_${id}`, revision: 3, updated_at: stamp }
}

function copy(over: Record<string, unknown>) {
  return {
    id: 'c1',
    title: 'Child',
    markdown: '# Child\n',
    mode: 'document',
    revision: 3,
    created_at: stamp,
    updated_at: stamp,
    ...over,
  }
}

interface Calls {
  list: string[]
  bodies: Record<string, unknown>
}

function serve(handlers: Record<string, (n: number) => Response | Promise<Response>>): Calls {
  const calls: Calls = { list: [], bodies: {} }
  const counts: Record<string, number> = {}
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const key = `${req.method} ${new URL(req.url).pathname}`
    calls.list.push(key)
    if (req.method === 'POST') calls.bodies[key] = await req.json().catch(() => null)
    counts[key] = (counts[key] ?? 0) + 1
    const handler = handlers[key]
    if (!handler) return json({ detail: { error: 'not_found' } }, 404)
    return await handler(counts[key] ?? 1)
  })
  return calls
}

function open(id: string) {
  const client = createApiClient('csrf', 'http://localhost')
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EditorPage client={client} workingCopyId={id} userId="u1" />
    </QueryClientProvider>,
  )
}

const published = {
  artifact_id: 'art1',
  version: 1,
  pinned: false,
  status: 'complete',
  home: { artifact_id: 'art1', version: 1, pinned: false },
  pages: [
    {
      working_copy_id: 'c1',
      outcome: 'published',
      unpublished_changes: false,
      receipt: { artifact_id: 'art1', page_id: 'ap_c1', version: 1, pinned: false },
    },
  ],
}

beforeEach(() => {
  resetPanels()
  assign.mockReset()
  vi.stubGlobal('location', { ...window.location, assign })
})
afterEach(() => vi.unstubAllGlobals())

describe('a draft page of a new document in the editor', () => {
  const child = (drafts: unknown[]) =>
    copy({
      parent_working_copy_id: 'root1',
      parent_title: 'Doc',
      draft_pages: drafts,
    })

  it('moves the panel preference to the artifact id when its publish goes through the document', async () => {
    writePanel('root1', { open: true, tab: 'pages' })
    const calls = serve({
      'GET /api/artifacts/working-copies/c1': () => json(child([draft('c1', 'Child', 1)])),
      'GET /api/artifacts/working-copies/root1': () => json(copy({ id: 'root1', revision: 9 })),
      'POST /api/artifacts/working-copies/root1/publish': () => json(published),
    })
    open('c1')
    const top = await screen.findByRole('button', { name: 'Publish' })
    await waitFor(() => expect((top as HTMLButtonElement).disabled).toBe(false))
    await userEvent.click(top)
    const buttons = await screen.findAllByRole('button', { name: 'Publish' })
    await userEvent.click(buttons[buttons.length - 1]!)
    await waitFor(() => expect(readPanel('art1')).toEqual({ open: true, tab: 'pages' }))
    expect(calls.bodies['POST /api/artifacts/working-copies/root1/publish']).toEqual({
      revision: 9,
      initiating_page: { working_copy_id: 'c1', revision: 3 },
    })
  })

  it('refetches its draft pages when the window gets focus, and the publish dialog counts them', async () => {
    serve({
      'GET /api/artifacts/working-copies/c1': (n) =>
        json(
          child(
            n === 1
              ? [draft('c1', 'Child', 1)]
              : [draft('c1', 'Child', 1), draft('c2', 'Second', 2)],
          ),
        ),
    })
    open('c1')
    const top = await screen.findByRole('button', { name: 'Publish' })
    await waitFor(() => expect((top as HTMLButtonElement).disabled).toBe(false))
    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    await userEvent.click(top)
    await screen.findByText(/its 2 pages/)
  })
})

describe('a draft page whose context changes elsewhere', () => {
  const child = (drafts: unknown[]) =>
    copy({ parent_working_copy_id: 'root1', parent_title: 'Doc', draft_pages: drafts })
  const attached = copy({
    artifact_id: 'art1',
    page_id: 'ap_c1',
    base_version: 1,
    published_revision: 3,
    parent_working_copy_id: null,
    draft_pages: [],
  })
  const partial = {
    ...published,
    status: 'partial',
    pages: [
      {
        working_copy_id: 'c1',
        outcome: 'failed',
        unpublished_changes: true,
        error: { code: 'invalid_content', message: 'invalid_content' },
      },
    ],
  }

  async function pressPublish() {
    const top = await screen.findByRole('button', { name: 'Publish' })
    await waitFor(() => expect((top as HTMLButtonElement).disabled).toBe(false))
    await userEvent.click(top)
  }

  async function publishFromDialog() {
    await pressPublish()
    const buttons = await screen.findAllByRole('button', { name: 'Publish' })
    await userEvent.click(buttons[buttons.length - 1]!)
  }

  it('does not open the dialog when the check of the document fails, and does not call it a change', async () => {
    serve({
      'GET /api/artifacts/working-copies/c1': (n) =>
        n === 1 ? json(child([draft('c1', 'Child', 1)])) : json({ detail: 'down' }, 500),
    })
    open('c1')
    await pressPublish()
    await screen.findByRole('button', { name: 'Try again' })
    expect(screen.getAllByRole('button', { name: 'Publish' })).toHaveLength(1)
    expect(assign).not.toHaveBeenCalled()
  })

  it('leaves for the server copy when the draft page was published with its document, instead of publishing through the old parent', async () => {
    const calls = serve({
      'GET /api/artifacts/working-copies/c1': (n) =>
        n === 1 ? json(child([draft('c1', 'Child', 1)])) : json(attached),
      'POST /api/artifacts/working-copies/root1/publish': () => json(published),
    })
    open('c1')
    await pressPublish()
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/artifacts/edit/c1'))
    expect(calls.list).not.toContain('POST /api/artifacts/working-copies/root1/publish')
    expect(screen.getAllByRole('button', { name: 'Publish' })).toHaveLength(1)
  })

  it('does not leave while the latest text is not saved', async () => {
    const calls = serve({
      'GET /api/artifacts/working-copies/c1': (n) =>
        n === 1 ? json(child([draft('c1', 'Child', 1)])) : json(attached),
      'PUT /api/artifacts/working-copies/c1': () => json({ detail: 'down' }, 500),
    })
    open('c1')
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /document actions$/i })).toBeTruthy(),
    )
    const title = await openTitle()
    await userEvent.type(title, 'x')
    await pressPublish()
    await waitFor(() => expect(calls.list).toContain('PUT /api/artifacts/working-copies/c1'))
    expect(assign).not.toHaveBeenCalled()
  })

  it('keeps the editor editable after Keep editing when the page stayed a draft', async () => {
    serve({
      'GET /api/artifacts/working-copies/c1': () => json(child([draft('c1', 'Child', 1)])),
      'GET /api/artifacts/working-copies/root1': () => json(copy({ id: 'root1', revision: 9 })),
      'POST /api/artifacts/working-copies/root1/publish': () => json(partial),
    })
    open('c1')
    await publishFromDialog()
    await userEvent.click(await screen.findByRole('button', { name: 'Keep editing' }))
    const document = await screen.findByRole('textbox', { name: 'Document' })
    await waitFor(() => expect(document.getAttribute('contenteditable')).toBe('true'))
    expect(assign).not.toHaveBeenCalled()
  })

  it('leaves for the server copy after Keep editing once the page became part of the published document', async () => {
    serve({
      'GET /api/artifacts/working-copies/c1': (n) =>
        n <= 2 ? json(child([draft('c1', 'Child', 1)])) : json(attached),
      'GET /api/artifacts/working-copies/root1': () => json(copy({ id: 'root1', revision: 9 })),
      'POST /api/artifacts/working-copies/root1/publish': () => json(published),
    })
    open('c1')
    await publishFromDialog()
    let editableAtNavigation: string | null = null
    assign.mockImplementationOnce(() => {
      editableAtNavigation =
        document.querySelector('[role="textbox"]')?.getAttribute('contenteditable') ?? null
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Keep editing' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/artifacts/edit/c1'))
    expect(editableAtNavigation).toBe('false')
    await waitFor(() => {
      const undo = screen.getByRole('button', { name: 'Undo' })
      expect(
        (undo as HTMLButtonElement).disabled || undo.getAttribute('aria-disabled') === 'true',
      ).toBe(true)
    })
  })

  it('stays locked when the page does not open, and Reload tries again', async () => {
    serve({
      'GET /api/artifacts/working-copies/c1': (n) =>
        n <= 2 ? json(child([draft('c1', 'Child', 1)])) : json(attached),
      'GET /api/artifacts/working-copies/root1': () => json(copy({ id: 'root1', revision: 9 })),
      'POST /api/artifacts/working-copies/root1/publish': () => json(published),
    })
    open('c1')
    await publishFromDialog()
    const keep = await screen.findByRole('button', { name: 'Keep editing' })
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      fireEvent.click(keep)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10_000)
      })
      expect(assign).toHaveBeenCalledTimes(1)
      const reload = screen.getByRole('button', { name: 'Reload' })
      expect(document.querySelector('[role="textbox"]')?.getAttribute('contenteditable')).toBe(
        'false',
      )
      fireEvent.click(reload)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(100)
      })
      expect(assign).toHaveBeenCalledTimes(2)
      expect(document.querySelector('[role="textbox"]')?.getAttribute('contenteditable')).toBe(
        'false',
      )
    } finally {
      vi.useRealTimers()
    }
  })

  it('decides from the newest check when an older answer arrives last', async () => {
    let release: (response: Response) => void = () => undefined
    const calls = serve({
      'GET /api/artifacts/working-copies/c1': (n) => {
        if (n === 1) return json(child([draft('c1', 'Child', 1)]))
        if (n === 2)
          return new Promise<Response>((resolve) => {
            release = resolve
          })
        return json(attached)
      },
      'POST /api/artifacts/working-copies/root1/publish': () => json(published),
    })
    open('c1')
    await pressPublish()
    await waitFor(() => expect(calls.list.length).toBeGreaterThan(1))
    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    await waitFor(() =>
      expect(calls.list.filter((c) => c === 'GET /api/artifacts/working-copies/c1').length).toBe(3),
    )
    await act(async () => {
      release(json(child([draft('c1', 'Child', 1)])))
    })
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/artifacts/edit/c1'))
    expect(calls.list).not.toContain('POST /api/artifacts/working-copies/root1/publish')
  })
})

describe('a published document whose pages are switched off', () => {
  it('still lists its pending draft pages', async () => {
    serve({
      'GET /api/artifacts/working-copies/root1': () =>
        json(
          copy({
            id: 'root1',
            title: 'Doc',
            artifact_id: 'art1',
            base_version: 1,
            published_revision: 3,
            draft_pages: [draft('d1', 'Pending page', 1)],
          }),
        ),
      'GET /api/artifacts/art1/pages': () =>
        json({ detail: { error: 'artifact_knowledge_spaces_disabled', message: 'off' } }, 404),
    })
    writePanel('art1', { open: true, tab: 'pages' })
    open('root1')
    await screen.findByText('Pending page')
  })
})

describe('the side panel buttons of the top bar', () => {
  it('opens the tab of the button, closes only from its own tab, and presses only the open tab', async () => {
    serve({
      'GET /api/artifacts/working-copies/root1': () =>
        json(
          copy({
            id: 'root1',
            title: 'Doc',
            artifact_id: 'art1',
            base_version: 1,
            published_revision: 3,
            draft_pages: [draft('d1', 'Pending page', 1)],
          }),
        ),
      'GET /api/artifacts/art1/pages': () =>
        json({ detail: { error: 'artifact_knowledge_spaces_disabled', message: 'off' } }, 404),
      'GET /api/artifacts/art1/comments': () => json({ data: [], may_comment: true }),
    })
    writePanel('art1', { open: false, tab: 'comments' })
    open('root1')
    const pages = await screen.findByRole('button', { name: /^Pages/ })
    const comments = await screen.findByRole('button', { name: /^Comments/ })
    expect(pages).toHaveAttribute('aria-pressed', 'false')

    await userEvent.click(comments)
    expect(readPanel('art1')).toEqual({ open: true, tab: 'comments' })
    expect(screen.getByRole('button', { name: /^Comments/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(screen.getByRole('button', { name: /^Pages/ })).toHaveAttribute('aria-pressed', 'false')

    await userEvent.click(screen.getByRole('button', { name: /^Pages/ }))
    expect(readPanel('art1')).toEqual({ open: true, tab: 'pages' })
    expect(screen.getByRole('button', { name: /^Pages/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: /^Comments/ })).toHaveAttribute(
      'aria-pressed',
      'false',
    )

    await userEvent.click(screen.getByRole('button', { name: /^Comments/ }))
    expect(readPanel('art1')).toEqual({ open: true, tab: 'comments' })

    await userEvent.click(screen.getByRole('button', { name: /^Comments/ }))
    expect(readPanel('art1')).toEqual({ open: false, tab: 'comments' })
  })

  it('treats the tab the panel falls back to as the open one when the saved tab is gone', async () => {
    serve({
      'GET /api/artifacts/working-copies/root1': () =>
        json(
          copy({
            id: 'root1',
            title: 'Doc',
            artifact_id: 'art1',
            base_version: 1,
            published_revision: 3,
          }),
        ),
      'GET /api/artifacts/art1/pages': () =>
        json({ detail: { error: 'artifact_knowledge_spaces_disabled', message: 'off' } }, 404),
      'GET /api/artifacts/art1/comments': () => json({ data: [], may_comment: true }),
    })
    writePanel('art1', { open: true, tab: 'pages' })
    open('root1')
    const hide = await screen.findByRole('button', { name: /^Comments/ })
    expect(hide).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(hide)
    expect(readPanel('art1')?.open).toBe(false)
  })
})
