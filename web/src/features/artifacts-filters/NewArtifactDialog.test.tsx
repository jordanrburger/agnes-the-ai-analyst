import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { NewArtifactDialog } from './NewArtifactDialog'
import { createErrorMessage, fileContentKey } from './newArtifactApi'
import { ApiError } from '../../api/errors'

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

describe('New artifact dialog', () => {
  it('publishes an uploaded HTML file with the default settings and hands back the artifact', async () => {
    const { onCreated } = mount()
    const dialog = await screen.findByRole('dialog', { name: 'New artifact' })
    expect(within(dialog).getByRole('tab', { name: 'Upload file' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    const file = new File(['<h1>Hello</h1>'], 'report.HTML', { type: 'text/html' })
    await userEvent.upload(dialog.querySelector<HTMLInputElement>('#pub-new-file')!, file)
    expect(within(dialog).getByText('report.HTML')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    expect(await createdBody()).toEqual({
      title: null,
      visibility: 'instance',
      design_system: null,
      html: '<h1>Hello</h1>',
    })
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith({ id: 'art 1', title: 'Hello' }))
  })

  it('sends a .md upload as Markdown', async () => {
    mount()
    const dialog = await screen.findByRole('dialog')
    const file = new File(['# Notes'], 'notes.markdown', { type: 'text/markdown' })
    await userEvent.upload(dialog.querySelector<HTMLInputElement>('#pub-new-file')!, file)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    expect(await createdBody()).toMatchObject({ markdown: '# Notes' })
  })

  it('asks for a file before publishing', async () => {
    mount()
    await userEvent.click(await screen.findByRole('button', { name: 'Publish' }))
    expect(await screen.findByText('Choose a file to upload.')).toBeInTheDocument()
    expect(requests.some((r) => r.method === 'POST')).toBe(false)
  })

  it('refuses a dropped file of another type', async () => {
    mount()
    const dialog = await screen.findByRole('dialog')
    const file = new File(['a,b'], 'data.csv', { type: 'text/csv' })
    await userEvent.upload(dialog.querySelector<HTMLInputElement>('#pub-new-file')!, file, {
      applyAccept: false,
    })
    expect(
      await screen.findByText('Only .html/.htm or .md/.markdown files can be published.'),
    ).toBeInTheDocument()
  })

  it('publishes pasted Markdown with the chosen title, visibility and systems', async () => {
    mount()
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('tab', { name: 'Paste Markdown' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    expect(
      await screen.findByText('Paste some Markdown, or switch to Upload file.'),
    ).toBeInTheDocument()

    await userEvent.type(screen.getByLabelText('Markdown'), '# Plan')
    await userEvent.type(screen.getByLabelText('Title (optional)'), '  Q4 plan  ')
    await pick('Who can open the link', 'Public — anyone with the link')
    await pick('Document type', 'Memo · starter/memo@1')
    await pick('Writing style', 'Plain English · starter/plain@1')
    await userEvent.click(screen.getByRole('combobox', { name: 'Design system' }))
    expect(screen.queryByRole('option', { name: /Draft system/ })).toBeNull()
    await userEvent.click(await screen.findByRole('option', { name: 'Acme (acme) · v3' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))

    expect(await createdBody()).toEqual({
      title: 'Q4 plan',
      visibility: 'public',
      design_system: 'ds-1@3',
      content_system: 'starter/memo@1',
      writing_style: 'starter/plain@1',
      markdown: '# Plan',
    })
  }, 20_000)

  it('offers only instance links when public links are off', async () => {
    mount({ publicLinks: false, defaultVisibility: 'public' })
    await userEvent.click(await screen.findByRole('combobox', { name: 'Who can open the link' }))
    expect(
      await screen.findByRole('option', { name: 'Instance — everyone signed in (per sharing)' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /Public/ })).toBeNull()
  })

  it('shows the server’s reason when publishing fails', async () => {
    handlers.set('POST /api/artifacts', () =>
      json(
        { detail: { error: 'too_large', message: 'The file is too large', hint: 'max 5 MB' } },
        413,
      ),
    )
    const { onCreated } = mount()
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('tab', { name: 'Paste Markdown' }))
    await userEvent.type(screen.getByLabelText('Markdown'), 'x')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    expect(await screen.findByText('The file is too large (max 5 MB)')).toBeInTheDocument()
    expect(onCreated).not.toHaveBeenCalled()
    expect(within(dialog).getByRole('button', { name: 'Publish' })).toBeEnabled()
  })

  it('closes on Cancel', async () => {
    const { onOpenChange } = mount()
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })
})

describe('new artifact helpers', () => {
  it('maps file names to the content field', () => {
    expect(fileContentKey('a.htm')).toBe('html')
    expect(fileContentKey('A.MD')).toBe('markdown')
    expect(fileContentKey('a.txt')).toBeNull()
  })

  it('words errors like the legacy page', () => {
    expect(createErrorMessage(new ApiError('x', 400, [], 'Title too long'))).toBe('Title too long')
    expect(createErrorMessage(new ApiError('x', 502))).toBe(
      'Could not create the Artifact (HTTP 502)',
    )
    expect(createErrorMessage(new ApiError('x', 400, [], { error: 'bad_ref' }))).toBe('bad_ref')
    expect(createErrorMessage(new Error('offline'))).toBe('Could not create the Artifact: offline')
  })
})
