import { File as NodeFile } from 'node:buffer'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/store/new'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string }[] = []
const forms: FormData[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const GUARDRAILS = {
  guardrails_enabled: true,
  llm_review_ready: false,
  min_body_chars: 50,
  min_command_description_chars: 20,
  min_description_chars: 30,
  min_distinct_words: 5,
  owner_username: 'ada',
  title_acronyms: { api: 'API' },
}

/**
 * Node's FormData, recording each multipart body the page builds.
 *
 * - jsdom's FormData and File cannot cross into Node's `Request`, which openapi-fetch builds.
 */
const NodeFormData = (await new Response(new URLSearchParams('a=b')).formData())
  .constructor as typeof FormData
class RecordingFormData extends NodeFormData {
  constructor() {
    super()
    forms.push(this)
  }
}

beforeEach(() => {
  vi.stubGlobal('FormData', RecordingFormData)
  handlers.clear()
  forms.length = 0
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(overrides: Record<string, Handler> = {}, isAdmin = false, entry = PAGE) {
  handlers.set('GET /api/store/guardrails', () => json(GUARDRAILS))
  handlers.set('GET /api/store/categories', () => json(['Analytics', 'Sales']))
  handlers.set('POST /api/store/entities/preview', () =>
    json({
      type: 'skill',
      name: 'my-api-tool',
      description: 'Answers questions about the revenue tables in plain words.',
      components: [{ file: 'SKILL.md', type: 'skill', name: 'my-api-tool', ok: true, issues: [] }],
      field_issues: [],
    }),
  )
  handlers.set('POST /api/store/entities/dryrun', () =>
    json({ inline_checks: {}, llm_error: null, would_publish: true, lint: { findings: [] } }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: isAdmin },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const zip = () => new NodeFile(['PK'], 'my-api-tool.zip', { type: 'application/zip' })
const upload = () => screen.getByRole('button', { name: 'Upload' })

async function readPackage() {
  expect(await screen.findByRole('radio', { name: /Skill/ })).toBeChecked()
  const input = await screen.findByLabelText('ZIP archive')
  await act(async () => {
    fireEvent.change(input, { target: { files: [zip()] } })
  })
  await waitFor(() =>
    expect(screen.getByRole('textbox', { name: 'Title' })).toHaveValue('My API Tool'),
  )
}

describe('StoreNewRoute', () => {
  it('reads the dropped package into the details and the preview', async () => {
    mount({}, false, `${PAGE}?type=skill`)
    expect(await screen.findByRole('radio', { name: /Skill/ })).toBeChecked()
    expect(upload()).toBeDisabled()
    await readPackage()
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('my-api-tool')
    expect(screen.getAllByText('/my-api-tool-by-ada', { exact: false })[0]).toBeInTheDocument()
    expect(await screen.findByText(/No advisory findings/)).toBeInTheDocument()
    expect(screen.queryByRole('radiogroup', { name: 'Publish as' })).not.toBeInTheDocument()
    expect(upload()).toBeEnabled()
  })

  it('follows the renamed package with the title and checks the new name', async () => {
    mount({}, false, `${PAGE}?type=skill`)
    await readPackage()
    const name = screen.getByRole('textbox', { name: 'Name' })
    fireEvent.change(name, { target: { value: 'revenue-api' } })
    expect(screen.getByRole('textbox', { name: 'Title' })).toHaveValue('Revenue API')
    await waitFor(
      () =>
        expect(forms.some((form) => form.get('name') === 'revenue-api' && !form.has('title'))).toBe(
          true,
        ),
      { timeout: 3000 },
    )
  })

  it('uploads the package and lands on the new listing', async () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    mount(
      { 'POST /api/store/entities': () => json({ id: 'e-42' }, 201) },
      true,
      `${PAGE}?type=skill`,
    )
    await readPackage()
    await userEvent.click(upload())
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/marketplace/flea/e-42'))
    const create = forms.at(-1)
    expect(create?.get('name')).toBe('my-api-tool')
    expect(create?.get('title')).toBe('My API Tool')
    expect(create?.get('publisher_kind')).toBe('organization')
    expect(sessionStorage.getItem('agnes.flash.toast')).toContain('review in progress')
  })

  it('keeps the user on the page with the reason when the upload is refused', async () => {
    mount(
      {
        'POST /api/store/entities': () =>
          json({ detail: { code: 'quota_exceeded', blocked_in_last_24h: 5, limit: 5 } }, 429),
      },
      false,
      `${PAGE}?type=skill`,
    )
    await readPackage()
    await userEvent.click(upload())
    expect(await screen.findByText(/too many rejected uploads/)).toBeInTheDocument()
    expect(forms.at(-1)?.has('publisher_kind')).toBe(false)
  })
})
