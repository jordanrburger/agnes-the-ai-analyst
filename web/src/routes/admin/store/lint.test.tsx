import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'
import { toastShown } from '../../../test-toasts'

// Rendered at its real route so the recomposed page — hooks plus one
// <IndexPage> — is exercised exactly as production mounts it (see
// features/knowledge-digests/KnowledgeDigestsPage.test.tsx for the same pattern).
const PILOT = '/admin/store/lint'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    calls.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const BLOAT_FINDING = {
  id: 'f1',
  run_id: 'r1',
  entity_id: 'e1',
  entity_name: 'Skill One',
  entity_type: 'skill',
  rule_id: 'bloat',
  severity: 'warn',
  message: 'This skill is unusually long for its purpose.',
  evidence: {},
  doc_url: 'https://example.com/guides/bloat',
  content_hash: 'h1',
  created_at: null,
}
const TRIGGER_FINDING = {
  id: 'f2',
  run_id: 'r1',
  entity_id: 'e1',
  entity_name: 'Skill One',
  entity_type: 'skill',
  rule_id: 'weak-trigger',
  severity: 'info',
  message: 'The description does not name when to use this skill.',
  evidence: {},
  doc_url: '',
  content_hash: 'h1',
  created_at: null,
}
const FINDINGS = [BLOAT_FINDING, TRIGGER_FINDING]
const LAST_RUN = {
  id: 'r1',
  trigger: 'admin',
  started_at: '2026-09-29T00:00:00Z',
  finished_at: '2026-09-29T00:05:00Z',
  entities_linted: 12,
  entities_skipped: 3,
  findings_count: 2,
}

function rowOf(text: string) {
  return screen.getByText(text).closest('tr') as HTMLElement
}

function mount(overrides: Record<string, Handler> = {}, entry: string = PILOT) {
  handlers.set('GET /api/admin/store/lint-findings', () =>
    json({ findings: FINDINGS, last_run: LAST_RUN }),
  )
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: PILOT, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('StoreLintPage', () => {
  it('renders one row per finding with the entity name/type and legacy classes', async () => {
    mount()
    await screen.findByText('This skill is unusually long for its purpose.')
    expect(screen.getAllByText('Skill One')[0]).toHaveClass('lint-entity')
    expect(screen.getAllByText('skill')[0]).toHaveClass('lint-type')
    expect(screen.getByText('warn')).toHaveClass('lint-sev', 'warn')
    expect(screen.getByText('info')).toHaveClass('lint-sev', 'info')
    expect(screen.getByText('bloat')).toHaveClass('lint-rule')
    expect(screen.getByRole('link', { name: 'Guideline →' })).toHaveAttribute(
      'href',
      'https://example.com/guides/bloat',
    )
  })

  it('shows the last-run summary line', async () => {
    mount()
    await screen.findByText('This skill is unusually long for its purpose.')
    expect(screen.getByText('Last run: admin · 12 linted · 2 findings')).toBeInTheDocument()
  })

  it('says no audit has run yet when there is no last run', async () => {
    mount({ 'GET /api/admin/store/lint-findings': () => json({ findings: [], last_run: null }) })
    await screen.findByText('No audit has run yet.')
  })

  it('shows the empty state when there are no findings', async () => {
    mount({ 'GET /api/admin/store/lint-findings': () => json({ findings: [], last_run: null }) })
    await screen.findByText('No advisory findings. Run an audit to check the current store.')
  })

  it('links back to Submissions, like the legacy page', async () => {
    mount()
    await screen.findByText('This skill is unusually long for its purpose.')
    expect(screen.getByRole('link', { name: 'Submissions' })).toHaveAttribute(
      'href',
      '/admin/store/submissions',
    )
  })

  it('dismisses a finding with no confirmation dialog', async () => {
    mount({ 'POST /api/admin/store/lint-dismiss': () => json({ dismissed: true }) })
    await screen.findByText('This skill is unusually long for its purpose.')
    await userEvent.click(within(rowOf('bloat')).getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    await screen.findByText('Dismissed.')
    const post = calls.find(
      (c) => c.method === 'POST' && c.path === '/api/admin/store/lint-dismiss',
    )
    expect(post?.body).toEqual({ entity_id: 'e1', rule_id: 'bloat' })
  })

  it('keeps Dismiss disabled until the list refetch lands', async () => {
    let finishRefetch: ((r: Response) => void) | undefined
    let listCalls = 0
    mount({
      'GET /api/admin/store/lint-findings': () => {
        listCalls += 1
        if (listCalls === 1) return json({ findings: FINDINGS, last_run: LAST_RUN })
        return new Promise<Response>((resolve) => {
          finishRefetch = resolve
        })
      },
      'POST /api/admin/store/lint-dismiss': () => json({ dismissed: true }),
    })
    await screen.findByText('This skill is unusually long for its purpose.')
    const dismiss = within(rowOf('bloat')).getByRole('button', { name: 'Dismiss' })
    await userEvent.click(dismiss)
    await screen.findByText('Dismissed.')
    expect(dismiss).toBeDisabled()

    finishRefetch?.(json({ findings: [TRIGGER_FINDING], last_run: LAST_RUN }))
    await waitFor(() => expect(screen.queryByText('bloat')).toBeNull())
  })

  it('reports a failed dismiss with the server detail', async () => {
    mount({ 'POST /api/admin/store/lint-dismiss': () => json({ detail: 'boom' }, 400) })
    await screen.findByText('This skill is unusually long for its purpose.')
    await userEvent.click(within(rowOf('bloat')).getByRole('button', { name: 'Dismiss' }))
    await screen.findByText(
      'Dismiss failed: The server did not accept that. Check what you entered and try again.',
    )
  })

  it('runs an audit and reports the outcome, like the legacy page', async () => {
    mount({
      'POST /api/admin/store/lint-audit': () =>
        json({
          skipped: false,
          run_id: 'r2',
          trigger: 'admin',
          entities_linted: 5,
          entities_skipped: 0,
          findings_count: 2,
        }),
    })
    await screen.findByText('This skill is unusually long for its purpose.')
    await userEvent.click(screen.getByRole('button', { name: 'Audit now' }))
    await screen.findByText('Audited 5 skills, 2 findings.')
    const post = calls.find((c) => c.method === 'POST' && c.path === '/api/admin/store/lint-audit')
    expect(post?.body).toEqual({ force: true })
  })

  it('shows "Auditing…" and disables the button while the audit runs', async () => {
    let finishAudit: ((r: Response) => void) | undefined
    mount({
      'POST /api/admin/store/lint-audit': () =>
        new Promise<Response>((resolve) => {
          finishAudit = resolve
        }),
    })
    await screen.findByText('This skill is unusually long for its purpose.')
    const audit = screen.getByRole('button', { name: 'Audit now' })
    await userEvent.click(audit)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Auditing…' })).toBeDisabled())

    finishAudit?.(
      json({
        skipped: false,
        run_id: 'r2',
        trigger: 'admin',
        entities_linted: 5,
        entities_skipped: 0,
        findings_count: 2,
      }),
    )
    await screen.findByRole('button', { name: 'Audit now' })
  })

  it('reports a skipped audit', async () => {
    mount({
      'POST /api/admin/store/lint-audit': () => json({ skipped: true, last_run: LAST_RUN }),
    })
    await screen.findByText('This skill is unusually long for its purpose.')
    await userEvent.click(screen.getByRole('button', { name: 'Audit now' }))
    await screen.findByText('Skipped — a recent audit already ran.')
  })

  it('reports a failed audit with the server detail', async () => {
    mount({ 'POST /api/admin/store/lint-audit': () => json({ detail: 'boom' }, 400) })
    await screen.findByText('This skill is unusually long for its purpose.')
    await userEvent.click(screen.getByRole('button', { name: 'Audit now' }))
    await screen.findByText(
      'Audit failed: The server did not accept that. Check what you entered and try again.',
    )
  })

  it('toggles the dismissed filter and re-fetches with the new param', async () => {
    const seenIncludeDismissed: string[] = []
    mount({
      'GET /api/admin/store/lint-findings': (req) => {
        seenIncludeDismissed.push(new URL(req.url).searchParams.get('include_dismissed') ?? 'false')
        return json({ findings: FINDINGS, last_run: LAST_RUN })
      },
    })
    await screen.findByText('This skill is unusually long for its purpose.')
    expect(screen.getByRole('button', { name: 'Show dismissed' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Show dismissed' }))
    await screen.findByRole('button', { name: 'Hide dismissed' })
    await waitFor(() => expect(seenIncludeDismissed).toEqual(['false', 'true']))
  })

  it('reports an audit that could not list skills as a failure', async () => {
    mount({
      'POST /api/admin/store/lint-audit': () =>
        json({ run_id: 'r2', trigger: 'admin', error: 'failed_to_list_skills' }),
    })
    await screen.findByText('This skill is unusually long for its purpose.')
    await userEvent.click(screen.getByRole('button', { name: 'Audit now' }))
    await toastShown('Audit failed: failed_to_list_skills', 'error')
    expect(screen.queryByText(/^Audited /)).toBeNull()
  })

  it('opens the dismissed view from a bookmarked ?include_dismissed=true', async () => {
    const seenIncludeDismissed: string[] = []
    mount(
      {
        'GET /api/admin/store/lint-findings': (req) => {
          seenIncludeDismissed.push(new URL(req.url).searchParams.get('include_dismissed') ?? '')
          return json({ findings: FINDINGS, last_run: LAST_RUN })
        },
      },
      `${PILOT}?include_dismissed=true`,
    )
    await screen.findByRole('button', { name: 'Hide dismissed' })
    expect(seenIncludeDismissed).toEqual(['true'])
  })

  it('does not offer Dismiss again once the inclusive view refetches the row', async () => {
    mount(
      { 'POST /api/admin/store/lint-dismiss': () => json({ dismissed: true }) },
      `${PILOT}?include_dismissed=true`,
    )
    await screen.findByText('This skill is unusually long for its purpose.')
    await userEvent.click(within(rowOf('bloat')).getByRole('button', { name: 'Dismiss' }))
    await screen.findByText('Dismissed.')
    const button = await within(rowOf('bloat')).findByRole('button', { name: 'Dismissed' })
    await waitFor(() => expect(calls.filter((c) => c.method === 'GET').length).toBe(2))
    expect(button).toBeDisabled()
  })

  it('shows the legacy failure text and toast when the list request fails', async () => {
    mount({ 'GET /api/admin/store/lint-findings': () => json({ detail: 'boom' }, 500) })
    await screen.findByText('Failed to load: boom')
    await toastShown(
      'Failed to load findings: Something went wrong on the server. Reload the page and try again.',
      'error',
    )
  })
})
