import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../../api/client'
import type { Bootstrap } from '../../../../bootstrap'
import { createAppRouter } from '../../../../router'
import { isValidOverrideReason } from '../../../../features/store-submission-detail/OverrideReason'

const PILOT = '/admin/store/submissions/sub1'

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

const SUB = {
  id: 'sub1',
  entity_id: 'e1',
  submitter_id: 'u1',
  submitter_email: 'ada@example.com',
  type: 'skill',
  name: 'weekly-report',
  version: 'deadbeefcafef00d1234',
  status: 'blocked_llm',
  inline_checks: {
    manifest: { status: 'pass', issues: [] },
    static_security: { status: 'pass', findings: [] },
    quality: { status: 'pass', template_placeholders: 0, issues: [] },
  },
  llm_findings: { risk_level: 'high', findings: [], summary: 'Looks risky' },
  reviewed_by_model: 'claude-sonnet-5',
  override_by: null,
  override_reason: null,
  file_size: 2048,
  bundle_sha256: 'abc123',
  bundle_purged_at: null,
  created_at: '2026-09-29T10:00:00Z',
  updated_at: '2026-09-29T10:05:00Z',
  entity_visibility_status: 'public',
  entity_version_history: [],
  entity_version_no: 3,
  version_no: 3,
}

const DETAIL = {
  sub: SUB,
  other_count: 0,
  override_email: '',
  submission_audit_rows: [],
  entity_audit_rows: [],
  entity_visibility_status: 'public',
  entity_version_no: 3,
  submission_version_no: 3,
  entity_installer_count: 0,
  submission_delete_scope: 'elsewhere' as const,
  entity_manage_url: '/admin/store/skills/e1',
  delete_blocked_reason: '2 installs depend on this skill',
  sibling_submissions: [],
  guardrails_llm_ready: true,
  review_state: null,
}

function mount(overrides: Record<string, Handler> = {}, entry: string = PILOT) {
  handlers.set('GET /api/admin/store/submissions/sub1/detail', () => json(DETAIL))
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

async function openMenu() {
  await userEvent.click(screen.getByRole('button', { name: 'More actions for weekly-report v3' }))
}

describe('StoreSubmissionDetailPage', () => {
  it('leads with the verdict and a facts band', async () => {
    mount()
    await screen.findByText('weekly-report v3')
    expect(screen.getByText('Skill submission')).toBeInTheDocument()
    expect(screen.getByText('Blocked by review')).toBeInTheDocument()
    expect(screen.getByText(/The LLM security review blocked it: Looks risky/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /All submissions/ })).toBeInTheDocument()
    const band = screen.getByLabelText('At a glance')
    expect(band).toHaveTextContent('Submitterada@example.com')
    expect(band).toHaveTextContent('Bundle size')
    expect(band).toHaveTextContent('Reviewed byclaude-sonnet-5')
  })

  it('keeps hashes and ids in the reference aside', async () => {
    mount()
    await screen.findByText('weekly-report v3')
    expect(screen.getByText('abc123')).toBeInTheDocument()
    expect(screen.getByText('deadbeefcafef00d1234')).toBeInTheDocument()
  })

  it('shows Override & approve and Retry review, and no delete, for a blocked submission with dependents', async () => {
    mount()
    await screen.findByText('weekly-report v3')
    expect(screen.getByRole('button', { name: 'Override & approve' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry review' })).toBeInTheDocument()
    await openMenu()
    expect(screen.getByRole('menuitem', { name: 'Rescan' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Manage this item' })).toHaveAttribute(
      'href',
      '/admin/store/skills/e1',
    )
    expect(screen.queryByRole('menuitem', { name: /Delete/ })).toBeNull()
    expect(screen.getByText(/No delete here/)).toBeInTheDocument()
  })

  it('hides Override for an approved submission without the old help copy', async () => {
    mount({
      'GET /api/admin/store/submissions/sub1/detail': () =>
        json({ ...DETAIL, sub: { ...SUB, status: 'approved' }, submission_delete_scope: 'item' }),
    })
    await screen.findByText('weekly-report v3')
    expect(screen.queryByRole('button', { name: 'Override & approve' })).toBeNull()
    expect(screen.queryByText(/Already approved/)).toBeNull()
    expect(screen.getByText('Passed every check.')).toBeInTheDocument()
    expect(screen.getByTitle('Re-run review checks against current rules')).toHaveTextContent(
      'Rescan',
    )
    await openMenu()
    expect(
      screen.getByRole('menuitem', { name: 'Delete this upload and its item' }),
    ).toBeInTheDocument()
  })

  it('links the submitter and shows a fallback Reviewed by fact without a model', async () => {
    mount({
      'GET /api/admin/store/submissions/sub1/detail': () =>
        json({ ...DETAIL, sub: { ...SUB, status: 'approved', reviewed_by_model: '' } }),
    })
    await screen.findByText('weekly-report v3')
    expect(screen.getByRole('link', { name: 'ada@example.com' })).toHaveAttribute(
      'href',
      '/admin/store/submissions?submitter=u1',
    )
    expect(screen.getByText('No model review')).toBeInTheDocument()
  })

  it('submits an override with the typed reason', async () => {
    mount({
      'POST /api/admin/store/submissions/sub1/override': () =>
        json({ ok: true, submission_id: 'sub1', entity_id: 'e1' }),
    })
    await screen.findByText('weekly-report v3')
    await userEvent.click(screen.getByRole('button', { name: 'Override & approve' }))
    await userEvent.type(
      screen.getByPlaceholderText(/Reason for overriding/),
      'Verified manually offline',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === 'POST' &&
            c.path === '/api/admin/store/submissions/sub1/override' &&
            (c.body as { reason?: string })?.reason === 'Verified manually offline',
        ),
      ).toBe(true),
    )
  })

  it('does not offer Retry review or Override while an LLM review is in flight', async () => {
    mount({
      'GET /api/admin/store/submissions/sub1/detail': () =>
        json({
          ...DETAIL,
          sub: { ...SUB, status: 'pending_llm' },
          guardrails_llm_ready: true,
          review_state: 'in_flight',
        }),
    })
    await screen.findByText('weekly-report v3')
    expect(screen.queryByRole('button', { name: 'Retry review' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Override & approve' })).not.toBeInTheDocument()
  })

  it.each([false, true])(
    'offers Override and Retry review when a submission is held (provider ready: %s)',
    async (ready) => {
      mount({
        'GET /api/admin/store/submissions/sub1/detail': () =>
          json({
            ...DETAIL,
            sub: { ...SUB, status: 'pending_llm' },
            guardrails_llm_ready: ready,
            review_state: 'held',
          }),
      })
      await screen.findByText('weekly-report v3')
      expect(screen.getByRole('button', { name: 'Retry review' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Override & approve' })).toBeInTheDocument()
      expect(screen.getByText(/Waiting for admin action/)).toBeInTheDocument()
    },
  )

  it('explains why an oversized override reason cannot be approved', async () => {
    mount()
    await screen.findByText('weekly-report v3')
    await userEvent.click(screen.getByRole('button', { name: 'Override & approve' }))
    const box = await screen.findByPlaceholderText(/Reason for overriding/)
    await userEvent.click(box)
    await userEvent.paste('x'.repeat(2001))
    expect(await screen.findByRole('alert')).toHaveTextContent('the limit is 2000')
  })

  it('measures the override reason in characters, as the server does', () => {
    expect(isValidOverrideReason('😀'.repeat(2000))).toBe(true)
    expect(isValidOverrideReason('😀'.repeat(2001))).toBe(false)
    expect(isValidOverrideReason('  abc  ')).toBe(false)
  })

  it('links Download bundle to the ZIP endpoint while the bundle is on disk', async () => {
    mount()
    await screen.findByText('weekly-report v3')
    await openMenu()
    expect(screen.getByRole('menuitem', { name: 'Download bundle' })).toHaveAttribute(
      'href',
      '/api/admin/store/submissions/sub1/bundle.zip',
    )
  })

  it('hides Download bundle once the bundle is purged', async () => {
    mount({
      'GET /api/admin/store/submissions/sub1/detail': () =>
        json({ ...DETAIL, sub: { ...SUB, bundle_purged_at: '2026-09-30T00:00:00Z' } }),
    })
    await screen.findByText('weekly-report v3')
    await openMenu()
    expect(screen.queryByRole('menuitem', { name: 'Download bundle' })).toBeNull()
  })

  it('describes an item-scope delete as removing the one unused upload', async () => {
    mount({
      'GET /api/admin/store/submissions/sub1/detail': () =>
        json({ ...DETAIL, submission_delete_scope: 'item' }),
    })
    await screen.findByText('weekly-report v3')
    await openMenu()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Delete this upload and its item' }))
    expect(await screen.findByText('Delete "weekly-report" for everyone?')).toBeInTheDocument()
    expect(screen.getByText(/nobody has it installed/)).toBeInTheDocument()
    expect(screen.queryByText(/uninstalls/)).toBeNull()
    expect(screen.queryByText(/every version/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Delete for everyone' })).toBeInTheDocument()
  })

  it('describes a record-scope delete as removing only the queue row', async () => {
    mount({
      'GET /api/admin/store/submissions/sub1/detail': () =>
        json({ ...DETAIL, sub: { ...SUB, entity_id: null }, submission_delete_scope: 'record' }),
    })
    await screen.findByText('weekly-report v3')
    await openMenu()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Delete submission record' }))
    expect(await screen.findByText('Delete this submission record?')).toBeInTheDocument()
    expect(screen.getByText(/only this queue row is removed/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete record' })).toBeInTheDocument()
  })

  it('shows a not-found state for a 404', async () => {
    mount({
      'GET /api/admin/store/submissions/sub1/detail': () => json({ detail: 'not found' }, 404),
    })
    await screen.findByText('This submission no longer exists.')
  })

  it('shows a failed state on a server error', async () => {
    mount({
      'GET /api/admin/store/submissions/sub1/detail': () => json({ detail: 'boom' }, 500),
    })
    await screen.findByText(/Couldn't load this submission\./)
  })
})
