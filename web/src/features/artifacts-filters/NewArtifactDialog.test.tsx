import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { NewArtifactDialog } from './NewArtifactDialog'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const requests: Request[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const STRUCTURES = [
  {
    ref: 'starter/memo@1',
    kind: 'starter',
    content_kind: 'structure',
    title: 'Memo',
    purpose: 'A short memo',
    publisher: 'Agnes',
  },
]
const STYLES = [
  {
    ref: 'starter/plain@1',
    kind: 'starter',
    content_kind: 'style',
    title: 'Plain English',
    purpose: 'Short sentences',
    publisher: 'Agnes',
  },
]
const DESIGN_SYSTEMS = [
  { id: 'ds-1', slug: 'acme', name: 'Acme', head_version: 3 },
  { id: 'ds-2', slug: 'draft', name: 'Draft system', head_version: null },
]

beforeEach(() => {
  handlers.clear()
  requests.length = 0
  handlers.set('GET /api/content-systems', (req) => {
    const kind = new URL(req.url).searchParams.get('kind')
    return json({ content_systems: kind === 'style' ? STYLES : STRUCTURES })
  })
  handlers.set('GET /api/design-systems', () => json({ data: DESIGN_SYSTEMS }))
  handlers.set('POST /api/artifacts', () => json({ id: 'art 1', title: 'Hello' }, 201))
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    requests.push(req.clone())
    const url = new URL(req.url)
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
})

function mount(props: Partial<Parameters<typeof NewArtifactDialog>[0]> = {}) {
  const onCreated = vi.fn()
  const onOpenChange = vi.fn()
  const client = createApiClient('csrf', 'http://localhost')
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <NewArtifactDialog
        open
        onOpenChange={onOpenChange}
        client={client}
        onCreated={onCreated}
        {...props}
      />
    </QueryClientProvider>,
  )
  return { onCreated, onOpenChange }
}

async function createdBody(): Promise<Record<string, unknown>> {
  await waitFor(() =>
    expect(requests.some((r) => r.method === 'POST' && r.url.endsWith('/api/artifacts'))).toBe(
      true,
    ),
  )
  const post = requests.find((r) => r.method === 'POST')!
  return (await post.json()) as Record<string, unknown>
}

async function pick(label: string, option: string) {
  await userEvent.click(screen.getByRole('combobox', { name: label }))
  await userEvent.click(await screen.findByRole('option', { name: option }))
}

function posts() {
  return requests.filter((r) => r.method === 'POST' && r.url.endsWith('/api/artifacts'))
}

describe('New artifact dialog', () => {
  it('publishes pasted Markdown with the chosen title, visibility and systems', async () => {
    const { onCreated } = mount()
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('tab', { name: 'Paste Markdown' }))
    await userEvent.type(screen.getByLabelText('Markdown'), '# Plan')
    await userEvent.type(screen.getByLabelText('Title (optional)'), '  Q4 plan  ')
    await pick('Who can open the link', 'Public — anyone with the link')
    await pick('Document type', 'Memo · starter/memo@1')
    await pick('Writing style', 'Plain English · starter/plain@1')
    await pick('Design system', 'Acme (acme) · v3')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    expect(await createdBody()).toEqual({
      title: 'Q4 plan',
      visibility: 'public',
      design_system: 'ds-1@3',
      content_system: 'starter/memo@1',
      writing_style: 'starter/plain@1',
      markdown: '# Plan',
    })
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith({ id: 'art 1', title: 'Hello' }))
  }, 20_000)

  it('opens on an answer handed over from chat and forgets the hand-over', async () => {
    localStorage.setItem(
      'agnes.newArtifact.draft',
      JSON.stringify({ title: 'ARR by region', markdown: 'ARR grew 4.1%.', at: Date.now() }),
    )
    mount()
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('tab', { name: 'Paste Markdown' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(screen.getByLabelText('Markdown')).toHaveValue('ARR grew 4.1%.')
    expect(screen.getByLabelText('Title (optional)')).toHaveValue('ARR by region')
    expect(localStorage.getItem('agnes.newArtifact.draft')).toBeNull()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    expect(await createdBody()).toMatchObject({
      title: 'ARR by region',
      markdown: 'ARR grew 4.1%.',
    })
  }, 20_000)

  it('ignores a stale hand-over', async () => {
    localStorage.setItem(
      'agnes.newArtifact.draft',
      JSON.stringify({ title: 'Old', markdown: 'Old answer', at: Date.now() - 10 * 60 * 1000 }),
    )
    mount()
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('tab', { name: 'Upload file' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    localStorage.removeItem('agnes.newArtifact.draft')
  })

  it('publishes nothing for a file it cannot publish', async () => {
    mount()
    const dialog = await screen.findByRole('dialog')
    const file = new File(['a,b'], 'data.csv', { type: 'text/csv' })
    await userEvent.upload(dialog.querySelector<HTMLInputElement>('#pub-new-file')!, file, {
      applyAccept: false,
    })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    expect(posts()).toHaveLength(0)
  })

  it('publishes to the instance when public links are off, whatever the default', async () => {
    mount({ publicLinks: false, defaultVisibility: 'public' })
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('tab', { name: 'Paste Markdown' }))
    await userEvent.type(screen.getByLabelText('Markdown'), 'x')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    expect(await createdBody()).toMatchObject({ visibility: 'instance' })
  })

  it('publishes once when Publish is pressed twice while the file is read', async () => {
    mount()
    const dialog = await screen.findByRole('dialog')
    const file = new File(['<h1>Hello</h1>'], 'report.html', { type: 'text/html' })
    await userEvent.upload(dialog.querySelector<HTMLInputElement>('#pub-new-file')!, file)
    const publish = within(dialog).getByRole('button', { name: 'Publish' })
    fireEvent.click(publish)
    fireEvent.click(publish)
    await createdBody()
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(posts()).toHaveLength(1)
  })
})
