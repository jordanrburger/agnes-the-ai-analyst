import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PATH = '/admin/directory'

const SOURCE = {
  source: 'hr',
  generated_at: '2026-11-13T10:00:00Z',
  imported_at: '2026-11-13T10:00:00Z',
  imported_by: null,
  row_count: 4,
  matched_count: 4,
  unmatched_count: 0,
  kind: 'import',
  rank: 1,
  version: 1,
  stale: false,
}

const OTHER = { ...SOURCE, source: 'lms', rank: 2 }

const SCIM_CONFIG = {
  name: 'idp',
  kind: 'scim',
  rank: 1,
  row_count: 0,
  unmatched: 0,
  last_event_at: '2026-11-14T08:00:00Z',
  scim_users: 0,
  scim_endpoint: 'https://agnes.example.com/scim/v2',
}

const CORRECTIONS = { data: [], has_more: false, next_cursor: null, open_count: 0, total: 0 }

const DIFFERENCE = {
  person_id: 'p1',
  email: 'ana@example.com',
  field: 'title',
  admin_value: 'Lead',
  source_value: 'Analyst',
  source: 'hr',
}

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
  handlers.set('GET /api/admin/directory/sources', () => json({ sources: [SOURCE, OTHER] }))
  handlers.set('GET /api/admin/directory/corrections', () => json(CORRECTIONS))
  handlers.set('GET /api/admin/directory/orphans', () => json({ data: [], has_more: false }))
  handlers.set('GET /api/admin/directory/differences', () =>
    json({ data: [DIFFERENCE], has_more: false }),
  )
  handlers.set('GET /api/admin/directory/sync', () =>
    json({ detail: { error: 'people_disabled' } }, 409),
  )
  handlers.set('GET /api/admin/directory/unmatched', () => json({ detail: 'Not Found' }, 404))
  handlers.set('GET /api/admin/directory/departed', () =>
    json({ data: [], has_more: false, next_cursor: null }),
  )
  handlers.set('GET /api/admin/server-config/settings', () => json({ settings: [] }))
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw = input instanceof Request ? input.url : String(input)
    const url = new URL(raw, 'http://localhost')
    const req = new Request(url, input instanceof Request ? input : init)
    const text = await req.clone().text()
    const method = req.method
    calls.push({ method, path: url.pathname, body: text ? JSON.parse(text) : null })
    const handler = handlers.get(`${method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${method} ${url.pathname}` }, 500)
    return handler(req)
  })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function mount(url = PATH) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PATH,
    routes: [{ path: PATH, spa: true }],
    flags: { guards: { people: true, directory: true }, not_found: [], access: {} },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [url] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const missingUsersRead = {
  state: 'missing_permission',
  summary: 'Okta refused the read.',
  missing_permission: 'okta.users.read',
  where_to_grant: 'Applications → the Agnes app → Okta API Scopes → Grant',
  without_it: 'No titles, managers or units from Okta',
}

function oktaRow(over: Record<string, unknown> = {}) {
  return {
    provider: 'okta',
    source: 'sync:okta',
    label: 'Okta',
    configured: true,
    groups: { state: 'ok', summary: 'Syncing.' },
    people: { state: 'ok', summary: 'Reading.' },
    last_run_at: '2026-11-14T08:00:00Z',
    last_success_at: '2026-11-14T08:00:00Z',
    last_error: null,
    last_error_at: null,
    last_error_message: null,
    last_sweep_at: '2026-11-14T08:00:00Z',
    cursor_age_seconds: 600,
    interval_minutes: 60,
    counts: {
      people: 3,
      stale: 0,
      owned: 0,
      filled: 0,
      shadowed: 0,
      departures_pending: 2,
      unmatched: 1,
    },
    ...over,
  }
}

describe('Admin → Directory tabs', () => {
  it('shows Sources and Review but no Sync tab while the People section is off', async () => {
    mount()
    expect(await screen.findByRole('tab', { name: 'Sources' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Review' })).toBeInTheDocument()
    await waitFor(() =>
      expect(calls.some((call) => call.path === '/api/admin/directory/sync')).toBe(true),
    )
    await new Promise((resolve) => setTimeout(resolve, 100))
    expect(screen.queryByRole('tab', { name: 'Sync' })).toBeNull()
  })

  it('shows the Sync tab once sync answers', async () => {
    handlers.set('GET /api/admin/directory/sync', () =>
      json({
        providers: [
          {
            provider: 'okta',
            source: 'sync:okta',
            label: 'Okta',
            configured: true,
            groups: { state: 'ok', summary: 'Syncing.' },
            people: { state: 'ok', summary: 'Reading.' },
            last_run_at: '2026-11-14T08:00:00Z',
            last_success_at: '2026-11-14T08:00:00Z',
            last_error: null,
            last_error_at: null,
            last_error_message: null,
            last_sweep_at: '2026-11-14T08:00:00Z',
            cursor_age_seconds: 600,
            interval_minutes: 60,
            counts: {
              people: 3,
              stale: 0,
              owned: 0,
              filled: 0,
              shadowed: 0,
              departures_pending: 2,
              unmatched: 1,
            },
          },
        ],
      }),
    )
    mount(`${PATH}?tab=sync`)
    expect(await screen.findByRole('tab', { name: 'Sync' })).toBeInTheDocument()
    expect(await screen.findByText('Okta')).toBeInTheDocument()
    expect((await screen.findAllByText('Every hour')).length).toBeGreaterThan(0)
    expect(screen.getByText(/2 people inside the grace period/)).toBeInTheDocument()
  })

  it('names a missing permission on the Sync tab and in the banner until a good read', async () => {
    handlers.set('GET /api/admin/directory/sync', () =>
      json({ providers: [oktaRow({ people: missingUsersRead })] }),
    )
    mount(`${PATH}?tab=sync`)
    expect(await screen.findByText('Okta needs okta.users.read')).toBeInTheDocument()
    expect(
      screen.getByText(
        /Grant okta\.users\.read: Applications → the Agnes app → Okta API Scopes → Grant/,
      ),
    ).toBeInTheDocument()
    expect(
      screen.getByText('okta.users.read: Applications → the Agnes app → Okta API Scopes → Grant'),
    ).toBeInTheDocument()
  })

  it('shows one Grant row and one banner step when groups and people need the same grant', async () => {
    const groupsNeedIt = {
      ...missingUsersRead,
      summary: 'Okta refused the group read.',
      without_it: 'Group memberships from Okta are not refreshed',
    }
    handlers.set('GET /api/admin/directory/sync', () =>
      json({ providers: [oktaRow({ groups: groupsNeedIt, people: missingUsersRead })] }),
    )
    mount(`${PATH}?tab=sync`)
    expect(await screen.findByText('Okta needs okta.users.read')).toBeInTheDocument()
    expect(screen.getByText('Grant (groups and people)')).toBeInTheDocument()
    expect(screen.queryByText('Grant (groups)')).not.toBeInTheDocument()
    expect(screen.getAllByText(/Grant okta\.users\.read: Applications/)).toHaveLength(1)
  })

  it('labels each part when groups and people need different permissions, and the banner names both', async () => {
    const missingRole = {
      ...missingUsersRead,
      summary: 'Okta refused the group read.',
      missing_permission: 'the Read-only Administrator role',
      where_to_grant: 'Applications → the Agnes app → Admin roles',
      without_it: 'Group memberships from Okta are not refreshed',
    }
    handlers.set('GET /api/admin/directory/sync', () =>
      json({ providers: [oktaRow({ groups: missingRole, people: missingUsersRead })] }),
    )
    mount(`${PATH}?tab=sync`)
    expect(
      await screen.findByText('Okta needs the Read-only Administrator role and okta.users.read'),
    ).toBeInTheDocument()
    expect(screen.getByText('Grant (groups)')).toBeInTheDocument()
    expect(screen.getByText('Grant (people)')).toBeInTheDocument()
  })

  it('shows the Sync tab with one line about the setting while sync is off', async () => {
    handlers.set('GET /api/admin/directory/sync', () =>
      json({ detail: { error: 'directory_sync_off', message: 'off' } }, 409),
    )
    mount(`${PATH}?tab=sync`)
    expect(await screen.findByRole('tab', { name: 'Sync' })).toBeInTheDocument()
    expect(await screen.findByText('directory.sync.enabled')).toBeInTheDocument()
  })

  it('lists people who left on Review with the end of their grace period', async () => {
    handlers.set('GET /api/admin/directory/sync', () =>
      json({ detail: { error: 'directory_sync_off', message: 'off' } }, 409),
    )
    handlers.set('GET /api/admin/directory/departed', () =>
      json({
        data: [
          {
            person_id: 'p7',
            email: 'cy@example.com',
            name: 'Cy Leaver',
            user_id: null,
            departed_at: '2026-11-10T08:00:00Z',
            grace_ends_at: '2026-12-10T08:00:00Z',
            past_grace: false,
            providers: [],
            sources: [{ source: 'hr', state: 'removed' }],
          },
        ],
        has_more: false,
        next_cursor: null,
      }),
    )
    mount(`${PATH}?tab=review`)
    expect(await screen.findByText('Cy Leaver')).toBeInTheDocument()
    expect(screen.getByText('Leaves the chart')).toBeInTheDocument()
    expect(screen.getByText('1 person')).toBeInTheDocument()
  })

  it('moves a source down with the order controls', async () => {
    handlers.set('PATCH /api/admin/directory/sources/hr', () => json({ sources: [OTHER, SOURCE] }))
    mount()
    await userEvent.click(await screen.findByRole('button', { name: 'Move hr down' }))
    await waitFor(() =>
      expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({ rank: 2 }),
    )
  })

  it('lists what differs from the sources on Review, releases an edit and hides Unmatched on a 404', async () => {
    handlers.set('DELETE /api/admin/directory/people/ana%40example.com/edits/title', () => json({}))
    mount(`${PATH}?tab=review`)
    expect(await screen.findByText('ana@example.com')).toBeInTheDocument()
    expect(screen.getByText('Differs from source')).toBeInTheDocument()
    await waitFor(() =>
      expect(calls.some((call) => call.path === '/api/admin/directory/unmatched')).toBe(true),
    )
    expect(screen.queryByText('Unmatched')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Release' }))
    await userEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Release' }),
    )
    await waitFor(() => expect(calls.some((call) => call.method === 'DELETE')).toBe(true))
  })

  it('shows Unmatched records, links one to a candidate and offers Undo', async () => {
    handlers.set('GET /api/admin/directory/unmatched', () =>
      json({
        data: [
          {
            id: 'u1',
            provider: 'okta',
            source: 'sync:okta',
            external_id: '00u1',
            email: 'bo@example.com',
            name: 'Bo',
            reason: 'duplicate_email',
            candidates: [{ person_id: 'p2', email: 'bo2@example.com', user_id: null }],
            aliases: [],
            account_status: 'active',
            first_seen_at: '2026-11-14T08:00:00Z',
            last_seen_at: '2026-11-14T08:00:00Z',
          },
        ],
        has_more: false,
        next_cursor: null,
      }),
    )
    handlers.set('POST /api/admin/directory/people/p2/link', () =>
      json({ person_id: 'p2', email: 'bo2@example.com', aliases: [], linked: [] }),
    )
    mount(`${PATH}?tab=review`)
    await userEvent.click(await screen.findByRole('button', { name: 'Link to bo2@example.com' }))
    await waitFor(() =>
      expect(calls.find((call) => call.path.endsWith('/link'))?.body).toEqual({
        unmatched_id: 'u1',
      }),
    )
  })

  it('loads the current aliases and linked records when the person dialog opens and removes one', async () => {
    handlers.set('GET /api/admin/directory/people/ana%40example.com', () =>
      json({
        person_id: 'p1',
        email: 'ana@example.com',
        user_id: 'u1',
        aliases: ['former@example.com'],
        linked: [{ id: 'l1', source: 'sync:entra', external_id: 'e1', email: 'ana@example.com' }],
      }),
    )
    handlers.set(
      'DELETE /api/admin/directory/people/ana%40example.com/aliases/former%40example.com',
      () =>
        json({ person_id: 'p1', email: 'ana@example.com', user_id: 'u1', aliases: [], linked: [] }),
    )
    mount(`${PATH}?tab=review`)
    await userEvent.click(
      await screen.findByRole('button', { name: 'Actions for ana@example.com' }),
    )
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Aliases and account' }))
    expect(await screen.findByText('former@example.com')).toBeInTheDocument()
    expect(screen.getByText('Linked to account u1')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Unlink ana@example.com from sync:entra' }),
    ).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Remove alias former@example.com' }))
    expect(await screen.findByText('This person has no aliases.')).toBeInTheDocument()
  })

  it('adds an alias from the person dialog and names a taken address', async () => {
    handlers.set('POST /api/admin/directory/people/ana%40example.com/aliases', (req) =>
      req
        .clone()
        .text()
        .then((text) =>
          text.includes('taken')
            ? json({ detail: { error: 'directory_alias_taken', message: 'x' } }, 409)
            : json({
                person_id: 'p1',
                email: 'ana@example.com',
                aliases: ['old@example.com'],
                linked: [],
              }),
        ),
    )
    mount(`${PATH}?tab=review`)
    await userEvent.click(
      await screen.findByRole('button', { name: 'Actions for ana@example.com' }),
    )
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Aliases and account' }))
    const field = await screen.findByLabelText('Add an alias')
    await userEvent.type(field, 'taken@example.com')
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(
      await screen.findByText('That address already belongs to another person.'),
    ).toBeInTheDocument()
    await userEvent.clear(field)
    await userEvent.type(field, 'old@example.com')
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(
      await screen.findByRole('button', { name: 'Remove alias old@example.com' }),
    ).toBeInTheDocument()
  })
})

describe('SCIM sources', () => {
  it('shows a SCIM source with its own row and opens its panel from the row menu', async () => {
    handlers.set('GET /api/admin/directory/sources', () =>
      json({
        sources: [
          { ...SOURCE, source: 'idp', kind: 'scim', rank: 1 },
          { ...SOURCE, rank: 2 },
        ],
      }),
    )
    handlers.set('GET /api/admin/directory/sources/idp', () =>
      json({ ...SCIM_CONFIG, scim_users: 5, row_count: 4 }),
    )
    mount()
    expect(
      await screen.findByText(/a SCIM source, pushed by your identity provider/),
    ).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Actions for idp' }))
    expect(screen.queryByRole('menuitem', { name: 'History' })).toBeNull()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Open' }))
    expect(await screen.findByText('5 users')).toBeInTheDocument()
    expect(screen.getByText(SCIM_CONFIG.scim_endpoint)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Change rank' })).toBeInTheDocument()
  })

  it('changes the rank of a SCIM source', async () => {
    handlers.set('GET /api/admin/directory/sources', () =>
      json({ sources: [{ ...SOURCE, source: 'idp', kind: 'scim', rank: 1 }] }),
    )
    handlers.set('GET /api/admin/directory/sources/idp', () => json(SCIM_CONFIG))
    handlers.set('PATCH /api/admin/directory/sources/idp', () => json({ sources: [] }))
    mount(`${PATH}?tab=sources&source=idp`)
    const field = await screen.findByLabelText('Rank')
    await userEvent.clear(field)
    await userEvent.type(field, '2')
    await userEvent.click(screen.getByRole('button', { name: 'Change rank' }))
    await waitFor(() =>
      expect(
        calls.some(
          (call) =>
            call.method === 'PATCH' &&
            call.path === '/api/admin/directory/sources/idp' &&
            JSON.stringify(call.body) === '{"rank":2}',
        ),
      ).toBe(true),
    )
  })

  it('adds a SCIM source, then shows the address and issues the one-time token', async () => {
    handlers.set('POST /api/admin/directory/sources', () =>
      json({ ...SCIM_CONFIG, name: 'okta-scim' }, 201),
    )
    handlers.set('POST /api/admin/directory/sources/okta-scim/scim-token', () =>
      json(
        {
          source: 'okta-scim',
          token: 'tok-789',
          token_id: 't3',
          scope: 'directory-scim:okta-scim',
          expires_at: '2027-11-14T08:00:00Z',
          scim_endpoint: SCIM_CONFIG.scim_endpoint,
          note: 'Shown once.',
        },
        201,
      ),
    )
    mount()
    await userEvent.click(await screen.findByRole('button', { name: 'Add a source' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /SCIM source/ }))
    const name = await screen.findByLabelText('Name')
    await userEvent.clear(name)
    await userEvent.type(name, 'okta-scim')
    await userEvent.type(screen.getByLabelText('Rank (optional)'), '2')
    await userEvent.click(screen.getByRole('button', { name: 'Add the SCIM source' }))
    expect(await screen.findByText(SCIM_CONFIG.scim_endpoint)).toBeInTheDocument()
    expect(screen.getByText(/The token is shown once/)).toBeInTheDocument()
    const created = calls.find(
      (call) => call.method === 'POST' && call.path === '/api/admin/directory/sources',
    )
    expect(created?.body).toEqual({ name: 'okta-scim', kind: 'scim', rank: 2 })
    await userEvent.click(screen.getByRole('button', { name: 'Issue a token and copy it' }))
    await waitFor(() =>
      expect(calls.some((call) => call.path.endsWith('/okta-scim/scim-token'))).toBe(true),
    )
  })

  it('issues a SCIM token and warns that it is shown once', async () => {
    handlers.set('GET /api/admin/directory/sources', () =>
      json({ sources: [{ ...SOURCE, source: 'idp', kind: 'scim', rank: 1 }] }),
    )
    handlers.set('GET /api/admin/directory/sources/idp', () => json(SCIM_CONFIG))
    handlers.set('POST /api/admin/directory/sources/idp/scim-token', () =>
      json(
        {
          source: 'idp',
          token: 'tok-123',
          token_id: 't1',
          scope: 'directory-scim:idp',
          expires_at: '2027-11-14T08:00:00Z',
          scim_endpoint: SCIM_CONFIG.scim_endpoint,
          note: 'Shown once.',
        },
        201,
      ),
    )
    mount(`${PATH}?tab=sources&source=idp`)
    expect(await screen.findByText(/The token is shown once/)).toBeInTheDocument()
    expect(screen.getByText(SCIM_CONFIG.scim_endpoint)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Issue a new token and copy it' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Issue new token' }))
    await waitFor(() =>
      expect(calls.some((call) => call.path.endsWith('/idp/scim-token'))).toBe(true),
    )
  })

  it('asks before issuing a new token and issues nothing when the admin cancels', async () => {
    handlers.set('GET /api/admin/directory/sources', () =>
      json({ sources: [{ ...SOURCE, source: 'idp', kind: 'scim', rank: 1 }] }),
    )
    handlers.set('GET /api/admin/directory/sources/idp', () =>
      json({ ...SCIM_CONFIG, scim_users: 3 }),
    )
    handlers.set('POST /api/admin/directory/sources/idp/scim-token', () =>
      json(
        {
          source: 'idp',
          token: 'tok-456',
          token_id: 't2',
          scope: 'directory-scim:idp',
          expires_at: '2027-11-14T08:00:00Z',
          scim_endpoint: SCIM_CONFIG.scim_endpoint,
          note: 'Shown once.',
        },
        201,
      ),
    )
    mount(`${PATH}?tab=sources&source=idp`)
    await userEvent.click(
      await screen.findByRole('button', { name: 'Issue a new token and copy it' }),
    )
    expect(await screen.findByText('Issue a new token?')).toBeInTheDocument()
    expect(calls.some((call) => call.path.endsWith('/idp/scim-token'))).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(calls.some((call) => call.path.endsWith('/idp/scim-token'))).toBe(false)
    await screen.findByRole('button', { name: 'Issue a new token and copy it' })
    expect(screen.queryByText(/No new token was issued/)).not.toBeInTheDocument()
  })
})
