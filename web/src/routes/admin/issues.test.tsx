import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { dropOn, typeComment } from '../../features/issues/commentEditorTesting'
import { createAppRouter } from '../../router'
import { toastShown } from '../../test-toasts'

const PILOT = '/admin/issues'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; query: URLSearchParams }[] = []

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
    calls.push({ method: req.method, path: url.pathname, query: url.searchParams })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const OPEN_ONE = {
  id: 'i1',
  number: 42,
  title: 'Export button does nothing',
  status: 'open',
  created_by: 'u1',
  created_by_email: 'ada@example.com',
  external_key: null,
  external_category: null,
  external_error: null,
  last_activity_at: '2026-09-20T10:00:00Z',
  created_at: '2026-09-20T09:00:00Z',
}
const RESOLVED_ONE = {
  ...OPEN_ONE,
  id: 'i2',
  number: 43,
  title: 'Dashboard is slow',
  status: 'resolved',
  external_key: 'TRACK-9',
  external_category: 'performance',
}

const COMMENT = {
  id: 'c1',
  issue_id: 'i1',
  author_id: 's1',
  author_email: 'support@example.com',
  author_display_name: 'Support desk',
  author_kind: 'support',
  body: 'Can you share the table name?',
  created_at: '2026-09-20T11:00:00Z',
  uploads: [],
  removed_attachments: [],
  unavailable_attachments: [],
  pending_attachments: [],
}

const DETAIL = {
  ...OPEN_ONE,
  kind: 'bug',
  body: 'Clicking Export shows a spinner forever.',
  source_surface: 'web',
  comment_count: 1,
  comments: [COMMENT],
  max_upload_bytes: 50_000_000,
}

const REFUSED = {
  detail: {
    error: 'replies_closed',
    message: 'This report is closed. If you still need help, report a new problem.',
  },
}

const DETAIL_HANDLERS: Record<string, Handler> = {
  'GET /api/issues/i1': () => json(DETAIL),
}

let lastRouter: ReturnType<typeof createAppRouter> | null = null

function mount(overrides: Record<string, Handler> = {}, entry = PILOT) {
  handlers.set('GET /api/admin/issues', (req) => {
    const statuses = new URL(req.url).searchParams.getAll('status')
    const facets = {
      status: [
        { value: 'open', count: 1 },
        { value: 'awaiting_customer', count: 1 },
        { value: 'resolved', count: 1 },
      ],
      parked: [{ value: 'parked', count: 0 }],
    }
    const data = [
      ...(statuses.length === 0 || statuses.includes('open') ? [OPEN_ONE] : []),
      ...(statuses.length === 0 || statuses.includes('resolved') ? [RESOLVED_ONE] : []),
    ]
    return json({ data, count: data.length, facets })
  })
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
  lastRouter = router
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

function rowOf(text: string) {
  return screen.getByText(text).closest('tr') as HTMLElement
}

async function pickFilter(group: string, value: string) {
  await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
  const menu = await screen.findByRole('menu', { name: 'Filter reports' })
  const category = within(menu).getByRole('button', { name: new RegExp(`^${group}`) })
  if (category.getAttribute('aria-expanded') !== 'true') await userEvent.click(category)
  const name = new RegExp(`^${value}`)
  const option = await waitFor(
    () =>
      within(menu).queryByRole('radio', { name }) ?? within(menu).getByRole('checkbox', { name }),
  )
  await userEvent.click(option)
  await userEvent.keyboard('{Escape}')
}

async function onlyStatus(value: string) {
  await userEvent.click(screen.getByRole('button', { name: 'Clear Status filter' }))
  await pickFilter('Status', value)
}

const routed = () =>
  lastRouter!.state.location.search as {
    status?: string
    report?: string
    f?: Record<string, string[]>
    order?: string
  }

describe('AdminIssuesPage', () => {
  it('loads the open reports by default and renders one row per report', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(
      screen.getByRole('button', { name: /^Edit filter — Status: Open, Waiting on reporter/ }),
    ).toBeInTheDocument()
    expect(screen.getByText('#42')).toBeInTheDocument()
    expect(screen.getByText(/ada@example\.com/)).toBeInTheDocument()
    expect(
      calls.some(
        (c) =>
          c.method === 'GET' &&
          c.path === '/api/admin/issues' &&
          c.query.getAll('status').join() === 'open,awaiting_customer',
      ),
    ).toBe(true)
  })

  it('filters by each status alone or combined and refetches', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    await onlyStatus('Resolved')
    await waitFor(() => expect(routed().status).toBe('resolved'))
    await waitFor(() => expect(screen.queryByText('Export button does nothing')).toBeNull())
    expect(screen.getByText('Dashboard is slow')).toBeInTheDocument()
    expect(
      calls
        .filter((c) => c.path === '/api/admin/issues')
        .at(-1)!
        .query.getAll('status'),
    ).toEqual(['resolved'])
    await pickFilter('Status', 'Open')
    await waitFor(() => expect(routed().status).toBe('open,resolved'))
    expect(
      calls
        .filter((c) => c.path === '/api/admin/issues')
        .at(-1)!
        .query.getAll('status'),
    ).toEqual(['open', 'resolved'])
    expect(
      screen.getByRole('button', { name: /^Edit filter — Status: Open, Resolved/ }),
    ).toBeVisible()
  })

  it('offers Parked only while some report is parked or the filter is on', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    const menu = await screen.findByRole('menu', { name: 'Filter reports' })
    expect(within(menu).queryByRole('checkbox', { name: /^Parked/ })).toBeNull()
    await userEvent.keyboard('{Escape}')
  })

  it('keeps Parked in the menu while it is on, so it can be switched off', async () => {
    mount({}, PILOT + '?f=' + encodeURIComponent(JSON.stringify({ parked: ['parked'] })))
    await screen.findByText('Export button does nothing')
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    const menu = await screen.findByRole('menu', { name: 'Filter reports' })
    await userEvent.click(within(menu).getByRole('checkbox', { name: /^Parked/ }))
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(routed().f).toBeUndefined())
  })

  it('keeps the report number next to the tracker key once a send has landed', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(screen.queryByRole('columnheader', { name: 'Support ticket' })).toBeNull()
    await onlyStatus('Resolved')
    await screen.findByText('TRACK-9')
    expect(screen.getByRole('columnheader', { name: 'Support ticket' })).toBeInTheDocument()
    expect(within(rowOf('Dashboard is slow')).getByText('#43')).toBeInTheDocument()
  })

  it('links the title to its own ?report= deep link', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    const link = within(rowOf('Export button does nothing')).getByRole('link', {
      name: 'Export button does nothing',
    })
    expect(link).toHaveAttribute('href', '/admin/issues?report=i1')
  })

  it('opens the report in a side panel from a ?report= deep link', async () => {
    mount(DETAIL_HANDLERS, PILOT + '?report=i1')
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    expect(within(panel).getByText('#42 Export button does nothing')).toBeInTheDocument()
  })

  it('shows who reported the report above the description', async () => {
    mount(DETAIL_HANDLERS, PILOT + '?report=i1')
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    expect(within(panel).getByText('Reported by ada@example.com')).toBeInTheDocument()
    expect(await within(panel).findByLabelText('Reply')).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'Send reply' })).toBeInTheDocument()
  })

  it('tells the admin replies are off on a closed report and offers no reply box', async () => {
    mount(
      {
        'GET /api/issues/i1': () =>
          json({ ...DETAIL, external_replies_closed: true, replies_open: false }),
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    expect(
      within(panel).getByText(
        'This report is closed in the support tracker, so replies are turned off.',
      ),
    ).toBeInTheDocument()
    expect(within(panel).getByText('Replies closed')).toBeInTheDocument()
    expect(within(panel).queryByLabelText('Reply')).toBeNull()
    expect(within(panel).queryByRole('button', { name: 'Send reply' })).toBeNull()
    expect(within(panel).queryByRole('button', { name: 'Report a new problem' })).toBeNull()
  })

  it('says the next reply moves a closed ticket on when replies stay open', async () => {
    mount(
      {
        'GET /api/issues/i1': () =>
          json({
            ...DETAIL,
            external_key: 'EXT-9',
            external_replies_closed: true,
            replies_open: true,
          }),
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    expect(await within(panel).findByLabelText('Reply')).toBeInTheDocument()
    expect(
      within(panel).getByText(
        "Tracked as EXT-9. That tracker owns this report's status. The ticket is closed there, so the next reply moves this report to a follow-up ticket.",
      ),
    ).toBeInTheDocument()
  })

  it('offers Clear external link on a report closed by a push that named no ticket', async () => {
    let unlinked: unknown = null
    mount(
      {
        'GET /api/issues/i1': () =>
          json({ ...DETAIL, external_replies_closed: true, replies_open: false }),
        'POST /api/admin/issues/i1/unlink-external': async (req) => {
          unlinked = await req.json()
          return json({ ...DETAIL, external_replies_closed: false, replies_open: true })
        },
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText(
      'The support tracker closed replies on this report without naming a ticket. Clearing the link turns replies back on.',
    )
    await userEvent.type(within(panel).getByLabelText('Reason'), 'closed by mistake')
    await userEvent.click(within(panel).getByRole('button', { name: 'Clear external link' }))
    await waitFor(() => expect(unlinked).toEqual({ reason: 'closed by mistake' }))
  })

  it('swaps the reply box for the notice when a reply is refused as closed', async () => {
    let closed = false
    mount(
      {
        'GET /api/issues/i1': () =>
          json({ ...DETAIL, external_replies_closed: closed, replies_open: !closed }),
        'POST /api/issues/i1/comments': () => {
          closed = true
          return json(REFUSED, 409)
        },
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    typeComment(await within(panel).findByLabelText('Reply'), 'Any update?')
    await userEvent.click(within(panel).getByRole('button', { name: 'Send reply' }))
    await within(panel).findByText(
      'This report is closed in the support tracker, so replies are turned off.',
    )
    expect(within(panel).queryByLabelText('Reply')).toBeNull()
    await toastShown(
      'Comment failed: This report is closed. If you still need help, report a new problem.',
      'error',
    )
  })

  it('attaches nothing dropped on a closed report and keeps the browser from opening it', async () => {
    mount(
      {
        'GET /api/issues/i1': () =>
          json({ ...DETAIL, external_replies_closed: true, replies_open: false }),
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    const notice = await within(panel).findByText(
      'This report is closed in the support tracker, so replies are turned off.',
    )
    expect(dropOn(notice, { files: [new File(['png'], 'shot.png', { type: 'image/png' })] })).toBe(
      true,
    )
    expect(within(panel).queryByText('shot.png')).toBeNull()
    expect(document.getElementById('iss-attach-chips')).toBeNull()
  })

  it('leaves a text drop on the resolution note to the browser', async () => {
    mount(DETAIL_HANDLERS, PILOT + '?report=i1')
    const panel = await screen.findByRole('dialog')
    const note = await within(panel).findByLabelText('Resolution note (optional)')
    expect(dropOn(note, { text: 'moved words' })).toBe(false)
  })

  it('starts the resolve note and the clear reason empty on another report', async () => {
    mount(
      {
        'GET /api/issues/i1': () => json(DETAIL),
        'GET /api/issues/i2': () =>
          json({ ...DETAIL, id: 'i2', number: 43, title: 'Dashboard is slow', comments: [] }),
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    const open = (id: string) =>
      act(async () => {
        await lastRouter!.navigate({ to: PILOT, search: { report: id } } as never)
      })
    await open('i2')
    await within(panel).findByText('#43 Dashboard is slow')
    await open('i1')
    await within(panel).findByText('#42 Export button does nothing')
    await userEvent.type(within(panel).getByLabelText(/Resolution note/), 'Fixed in 1.2.4')
    expect(within(panel).getByLabelText(/Resolution note/)).toHaveValue('Fixed in 1.2.4')
    await open('i2')
    await within(panel).findByText('#43 Dashboard is slow')
    expect(within(panel).getByLabelText(/Resolution note/)).toHaveValue('')
  })

  it('resolves an open report with its note and refreshes the queue', async () => {
    let posted: unknown = null
    mount(
      {
        ...DETAIL_HANDLERS,
        'POST /api/admin/issues/i1/resolve': async (req) => {
          posted = await req.json()
          return json({ ...OPEN_ONE, status: 'resolved' })
        },
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    const before = calls.filter((c) => c.path === '/api/admin/issues').length
    await userEvent.type(within(panel).getByLabelText(/Resolution note/), 'Fixed in 1.2.4')
    await userEvent.click(within(panel).getByRole('button', { name: 'Resolve' }))
    await waitFor(() =>
      expect(calls.filter((c) => c.path === '/api/admin/issues').length).toBeGreaterThan(before),
    )
    expect(posted).toEqual({ resolution_note: 'Fixed in 1.2.4' })
    await toastShown('Resolved #42.', 'success')
  })

  it('offers Mark waiting on reporter only when the server allows it, and sends it', async () => {
    let posted: unknown = null
    mount(
      {
        'GET /api/issues/i1': () => json({ ...DETAIL, awaiting_reporter: 'mark' }),
        'POST /api/admin/issues/i1/awaiting-reporter': async (req) => {
          posted = await req.json()
          return json({ ...OPEN_ONE, status: 'awaiting_customer' })
        },
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await userEvent.click(
      await within(panel).findByRole('button', { name: 'Mark waiting on reporter' }),
    )
    await waitFor(() => expect(posted).toEqual({ waiting: true }))
    await toastShown('Marked #42 waiting on its reporter.', 'success')
  })

  it('offers no waiting action when the server does not', async () => {
    mount(DETAIL_HANDLERS, PILOT + '?report=i1')
    const panel = await screen.findByRole('dialog')
    await within(panel).findByRole('button', { name: 'Resolve' })
    expect(within(panel).queryByRole('button', { name: 'Mark waiting on reporter' })).toBeNull()
    expect(within(panel).queryByRole('button', { name: 'Back to open' })).toBeNull()
  })

  it('says a tracked report is resolved in its tracker and offers no Resolve button', async () => {
    mount(
      {
        'GET /api/issues/i1': () =>
          json({ ...DETAIL, external_key: 'TRACK-7', external_error: null }),
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText(/resolve it in the support tracker/)
    expect(within(panel).queryByRole('button', { name: 'Resolve' })).toBeNull()
    expect(within(panel).getByText(/That tracker owns this report/)).toBeInTheDocument()
  })

  it('names who resolved a report in the support tracker', async () => {
    mount(
      {
        'GET /api/issues/i1': () =>
          json({
            ...DETAIL,
            status: 'resolved',
            external_key: 'TRACK-7',
            resolved_by: 'Automation',
            resolved_at: '2026-09-21T10:00:00Z',
          }),
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await waitFor(() =>
      expect(panel.querySelector('#iss-resolved-banner')).toHaveTextContent('Automation'),
    )
  })

  it('arms Clear external link only once a reason is typed and sends it', async () => {
    let posted: unknown = null
    mount(
      {
        'GET /api/issues/i1': () => json({ ...DETAIL, external_key: 'TRACK-7' }),
        'POST /api/admin/issues/i1/unlink-external': async (req) => {
          posted = await req.json()
          return json({ ...OPEN_ONE, number: 42, cleared_external_key: 'TRACK-7' })
        },
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    const clear = await within(panel).findByRole('button', { name: 'Clear external link' })
    expect(clear).toHaveAttribute('aria-disabled', 'true')
    await userEvent.type(within(panel).getByLabelText('Reason'), 'Tracker was decommissioned')
    const armed = within(panel).getByRole('button', { name: 'Clear external link' })
    expect(armed).toBeEnabled()
    await userEvent.click(armed)
    await waitFor(() => expect(posted).toEqual({ reason: 'Tracker was decommissioned' }))
    await toastShown('Released #42 from TRACK-7.')
  })

  it('shows a parked send failure with the tracker error verbatim', async () => {
    mount(
      { 'GET /api/issues/i1': () => json({ ...DETAIL, external_error: 'tracker rejected it' }) },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText(/Never filed/)
    expect(within(panel).getByText('tracker rejected it')).toBeInTheDocument()
  })

  it('shows the mirror-gap notice when the server lists unmet settings', async () => {
    mount({
      'GET /api/admin/issues': () =>
        json({
          data: [OPEN_ONE],
          count: 1,
          mirror_gap: [{ name: 'AGNES_SUPPORT_INTAKE_URL', why: 'unset' }],
        }),
    })
    await screen.findByText('Some reports here are waiting for a tracker')
    const items = within(document.getElementById('iss-mirror-gap')!).getAllByRole('listitem')
    expect(items).toHaveLength(1)
    expect(items[0]).toHaveTextContent('AGNES_SUPPORT_INTAKE_URL — unset')
  })

  it('shows no mirror-gap notice when nothing is missing', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(screen.queryByText('Some reports here are waiting for a tracker')).toBeNull()
  })

  it('labels a waiting report as waiting on the reporter and shows a parked send', async () => {
    mount({
      'GET /api/admin/issues': () =>
        json({
          data: [{ ...OPEN_ONE, status: 'awaiting_customer', external_error: 'tracker rejected' }],
          count: 1,
        }),
    })
    await screen.findByText('Export button does nothing')
    expect(screen.getByText('Waiting on reporter')).toBeInTheDocument()
    expect(
      screen.getByText('Parked', { selector: '.status-mark__label' }).closest('[title]'),
    ).toHaveAttribute('title', 'tracker rejected')
  })

  it('shows the empty-tab message for a status with no rows', async () => {
    mount({ 'GET /api/admin/issues': () => json({ data: [], count: 0 }) })
    await screen.findByText('No reports.')
  })

  it('shows the Category and Support ticket columns on every tab when the server says the instance categorizes', async () => {
    mount({
      'GET /api/admin/issues': () => json({ data: [OPEN_ONE], count: 1, categorizes: true }),
    })
    await screen.findByText('Export button does nothing')
    expect(screen.getByRole('columnheader', { name: 'Category' })).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Support ticket' })).toBeInTheDocument()
  })

  it('hides the Category column when the server says the instance does not categorize', async () => {
    mount({
      'GET /api/admin/issues': () => json({ data: [RESOLVED_ONE], count: 1, categorizes: false }),
    })
    await screen.findByText('Dashboard is slow')
    expect(screen.queryByRole('columnheader', { name: 'Category' })).toBeNull()
  })

  it('falls back to the loaded rows when the server does not report categorizes', async () => {
    mount()
    await screen.findByText('Export button does nothing')
    expect(screen.queryByRole('columnheader', { name: 'Category' })).toBeNull()
    await pickFilter('Status', 'Resolved')
    await screen.findByText('Dashboard is slow')
    expect(screen.getByRole('columnheader', { name: 'Category' })).toBeInTheDocument()
    expect(screen.getByText('performance')).toBeInTheDocument()
  })

  it('reports a load failure through the shared toast', async () => {
    const view = mount({ 'GET /api/admin/issues': () => json({ detail: 'boom' }, 500) })
    await within(view.container).findByText(/Failed to load/)
    await toastShown(
      'Failed to load: Something went wrong on the server. Reload the page and try again.',
      'error',
    )
  })
})

describe('AdminIssuesPage responder controls', () => {
  const DATA = { id: 'data', name: 'Data team', kind: 'group' }
  const COORDINATORS = { id: 'default', name: 'Coordinators', kind: 'group' }
  const triage = (responder: typeof DATA, version: number) => ({
    state: 'decided',
    version,
    responder,
    moves: [],
    reassign_to: [COORDINATORS],
  })

  it('shows the team, reassigns and resolves a report the admin does not hold', async () => {
    let responder = DATA
    let version = 3
    const posted: Record<string, unknown> = {}
    mount(
      {
        'GET /api/admin/issues': () => json({ data: [{ ...OPEN_ONE, responder }], count: 1 }),
        'GET /api/issues/i1': () => json({ ...DETAIL, triage: triage(responder, version) }),
        'POST /api/issues/i1/reassign': async (req) => {
          posted.reassign = await req.json()
          responder = COORDINATORS
          version = 4
          return json({ number: 42, version, responder })
        },
        'POST /api/issues/i1/resolve': async (req) => {
          posted.resolve = await req.json()
          return json({ ...OPEN_ONE, status: 'resolved' })
        },
      },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Team: Data team')
    expect(screen.getByRole('columnheader', { name: 'Team', hidden: true })).toBeInTheDocument()
    expect(within(rowOf('Export button does nothing')).getByText('Data team')).toBeInTheDocument()

    await userEvent.click(within(panel).getByRole('combobox', { name: 'Reassign to' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Coordinators' }))
    await userEvent.type(within(panel).getByLabelText('Reason'), 'misrouted')
    await userEvent.click(within(panel).getByRole('button', { name: 'Reassign' }))
    await toastShown('Moved #42 to Coordinators.')
    expect(posted.reassign).toEqual({ to: 'default', reason: 'misrouted', version: 3 })
    await within(panel).findByText('Team: Coordinators')
    expect(within(panel).getByLabelText('Reason')).toHaveValue('')
    await within(rowOf('Export button does nothing')).findByText('Coordinators')

    await userEvent.click(within(panel).getByRole('button', { name: 'Resolve' }))
    await toastShown('Resolved #42.', 'success')
    expect(posted.resolve).toEqual({ resolution_note: null, version: 4 })
    expect(calls.some((c) => c.path === '/api/admin/issues/i1/resolve')).toBe(false)
  })
})

describe('AdminIssuesPage duplicate mark', () => {
  const DATA = { id: 'data', name: 'Data team', kind: 'group' }
  const triage = (refusal: string | null) => ({
    state: 'decided',
    version: 3,
    responder: DATA,
    moves: [],
    reassign_to: [],
    marks_duplicate: refusal === null,
    duplicate_refusal: refusal,
  })

  const open = async (detail: Record<string, unknown>) => {
    mount(
      {
        'GET /api/admin/issues': () => json({ data: [{ ...OPEN_ONE, responder: DATA }], count: 1 }),
        'GET /api/issues/i1': () => json(detail),
      },
      PILOT + '?report=i1',
    )
    return screen.findByRole('dialog')
  }

  it('offers the mark on a report a team the admin is not in holds', async () => {
    const panel = await open({ ...DETAIL, triage: triage(null) })
    expect(
      await within(panel).findByRole('button', { name: 'Mark as duplicate…' }),
    ).toBeInTheDocument()
  })

  it('says why a report cannot be marked a duplicate instead of hiding the action', async () => {
    const panel = await open({
      ...DETAIL,
      external_key: 'TRACK-9',
      triage: triage('withdraw_not_available'),
    })
    await waitFor(() =>
      expect(
        within(panel)
          .getAllByRole('status')
          .some((s) => s.textContent?.includes('TRACK-9')),
      ).toBe(true),
    )
    expect(within(panel).queryByRole('button', { name: 'Mark as duplicate…' })).toBeNull()
  })
})

describe('AdminIssuesPage thread', () => {
  const THREAD = [
    { ...COMMENT, id: 't1', author_kind: 'reporter', author_display_name: 'Ada', body: 'Mine' },
    { ...COMMENT, id: 't2', author_kind: 'admin', author_display_name: 'Grace', body: 'Ours' },
    { ...COMMENT, id: 't3', author_kind: 'support', author_display_name: 'Desk', body: 'Theirs' },
  ]

  it('sides the thread by the same rule as the reporter page', async () => {
    mount(
      { 'GET /api/issues/i1': () => json({ ...DETAIL, comments: THREAD }) },
      PILOT + '?report=i1',
    )
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Mine')
    const card = (body: string) => within(panel).getByText(body).closest('li') as HTMLElement
    expect(card('Mine')).toHaveClass('tw:self-start')
    expect(card('Ours')).toHaveClass('tw:self-end')
    expect(card('Ours').style.boxShadow).toBe('')
    expect(card('Theirs')).toHaveClass('tw:self-end')
    expect(card('Theirs').style.boxShadow).toContain('var(--ds-support-line)')
  })

  it('keeps the last good report on screen when a refresh fails', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      let served = 0
      mount(
        {
          'GET /api/issues/i1': () => {
            served += 1
            return served > 1 ? json({ detail: 'boom' }, 500) : json(DETAIL)
          },
        },
        PILOT + '?report=i1',
      )
      const panel = await screen.findByRole('dialog')
      await within(panel).findByText('Clicking Export shows a spinner forever.')
      await vi.advanceTimersByTimeAsync(10_000)
      await waitFor(() => expect(served).toBeGreaterThan(1))
      expect(
        within(panel).getByText('Clicking Export shows a spinner forever.'),
      ).toBeInTheDocument()
      expect(within(panel).queryByText(/Failed to load/)).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('AdminIssuesPage list state', () => {
  const lastList = () =>
    calls.filter((c) => c.method === 'GET' && c.path === '/api/admin/issues').at(-1)!.query

  it('reads old status links as before', async () => {
    mount({}, PILOT + '?status=active')
    await screen.findByText('Export button does nothing')
    expect(lastList().getAll('status')).toEqual(['open', 'awaiting_customer'])
    expect(
      screen.getByRole('button', { name: /^Edit filter — Status: Open, Waiting on reporter/ }),
    ).toBeVisible()
  })

  it('keeps the status in the address, with a report open', async () => {
    mount(DETAIL_HANDLERS, PILOT + '?status=all&report=i1')
    const panel = await screen.findByRole('dialog')
    await within(panel).findByText('Clicking Export shows a spinner forever.')
    await userEvent.click(within(panel).getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(routed().status).toBe('all')
    expect(screen.queryByRole('button', { name: /^Edit filter — Status/ })).toBeNull()
    expect(screen.getByText('Dashboard is slow')).toBeInTheDocument()

    await pickFilter('Status', 'Resolved')
    await waitFor(() => expect(routed().status).toBe('resolved'))
    expect(
      within(rowOf('Dashboard is slow')).getByRole('link', { name: 'Dashboard is slow' }),
    ).toHaveAttribute('href', '/admin/issues?status=resolved&report=i2')

    await pickFilter('Status', 'Open')
    await waitFor(() => expect(routed().status).toBe('open,resolved'))
    await pickFilter('Status', 'Waiting on reporter')
    await waitFor(() => expect(routed().status).toBe('open,awaiting_customer,resolved'))
    await pickFilter('Status', 'Resolved')
    await waitFor(() => expect(routed().status).toBeUndefined())
    await screen.findByText('Export button does nothing')

    await userEvent.click(screen.getByRole('button', { name: 'Clear Status filter' }))
    await waitFor(() => expect(routed().status).toBe('all'))
  })

  it('sends each filter and the order from the address, and counts what the server counts', async () => {
    mount(
      {
        'GET /api/admin/issues': (req) => {
          const facets = new URL(req.url).searchParams.get('facets') === 'true'
          return json({
            data: [OPEN_ONE],
            count: 1,
            truncated: { limit: 200, total: 230 },
            ...(facets
              ? {
                  facets: {
                    status: [
                      { value: 'open', count: 200 },
                      { value: 'awaiting_customer', count: 30 },
                      { value: 'resolved', count: 4 },
                    ],
                    team: [
                      { value: 'data', label: 'Data team', count: 120 },
                      { value: '~triage', label: 'Waiting for triage', count: 9 },
                    ],
                    reporter: [{ value: 'u1', label: 'Ada Lovelace', count: 230 }],
                    parked: [{ value: 'parked', count: 3 }],
                    created: [
                      { value: '7d', count: 12 },
                      { value: '30d', count: 40 },
                      { value: '90d', count: 90 },
                      { value: '365d', count: 230 },
                    ],
                  },
                }
              : {}),
          })
        },
      },
      PILOT + '?order=created&f=' + encodeURIComponent(JSON.stringify({ team: ['data'] })),
    )
    await screen.findByText('Export button does nothing')
    expect(lastList().getAll('team')).toEqual(['data'])
    expect(lastList().get('order')).toBe('created')
    expect(lastList().get('facets')).toBe('true')
    expect(screen.getByRole('button', { name: /^Edit filter — Team: Data team/ })).toBeVisible()
    expect(screen.getByText('230 reports')).toBeInTheDocument()

    await pickFilter('Reporter', 'Ada Lovelace')
    await waitFor(() => expect(routed().f).toEqual({ team: ['data'], reporter: ['u1'] }))
    await pickFilter('Created', 'Last 30 days')
    await waitFor(() => expect(lastList().get('created')).toBe('30d'))
    await userEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    await userEvent.click(
      within(await screen.findByRole('menu', { name: 'Filter reports' })).getByRole('checkbox', {
        name: /^Parked/,
      }),
    )
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(lastList().get('parked')).toBe('true'))
    expect(lastList().getAll('reporter')).toEqual(['u1'])
    expect(routed().order).toBe('created')

    await userEvent.click(screen.getByRole('button', { name: /^Display/ }))
    const ordering = await screen.findByRole('combobox', { name: 'Ordering' })
    expect(ordering).toHaveTextContent('Created')
    await userEvent.click(ordering)
    await userEvent.click(await screen.findByRole('option', { name: 'Last activity' }))
    await waitFor(() => expect(routed().order).toBeUndefined())
    expect(lastList().get('order')).toBeNull()
  })

  it('shows how many reports match and loads the ones past the first page', async () => {
    const later = { ...OPEN_ONE, id: 'i7', number: 50, title: 'Past the first page' }
    mount({
      'GET /api/admin/issues': (req) =>
        new URL(req.url).searchParams.get('offset') === '1'
          ? json({ data: [later], count: 1 })
          : json({ data: [OPEN_ONE], count: 1, truncated: { limit: 200, total: 2 } }),
    })
    await screen.findByText('Export button does nothing')
    expect(screen.getByText(/Loaded 1 of 2/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }))
    await screen.findByText('Past the first page')
    expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull()
  })
})
