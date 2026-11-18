import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../api/errors'
import type { ServerConfigApi, SettingsResponse } from '../api'
import { AreaConnections } from '.'

const DATA = {
  areas: [],
  settings: [{ key: 'features.google_group_source', value: true }],
  cards: [
    {
      card_id: 'sso-section',
      title: 'SSO',
      area: 'access',
      group: 'Sign-in',
      items: [],
      href: '#',
    },
    {
      card_id: 'group-sources-section',
      title: 'Group sources',
      area: 'access',
      group: 'Sign-in',
      items: [],
      href: '#',
    },
  ],
} as unknown as SettingsResponse

const client = {
  connectionTests: vi.fn().mockResolvedValue({ results: {} }),
  recordConnectionTest: vi.fn().mockResolvedValue(undefined),
  overview: vi.fn().mockResolvedValue({}),
} as unknown as ServerConfigApi

const ok = (data: unknown) => ({ data, response: new Response('{}', { status: 200 }) })
const fail = (status: number, detail: string) => ({
  error: { detail },
  response: new Response('{}', { status }),
})

function renderIn(api: unknown, data: SettingsResponse = DATA) {
  const ui: ReactNode = (
    <AreaConnections api={api as never} data={data} area="access" client={client} />
  )
  const rootRoute = createRootRoute({ component: () => <>{ui}</> })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const registration = {
  preset: 'entra',
  label: 'Microsoft Entra',
  app_type: 'Web app',
  redirect_uri: 'https://agnes.example.com/auth/sso/callback',
  scopes: 'openid email profile',
  subject_claim: 'oid',
  realm_claim: 'tid',
  required_claims: ['email'],
  assignment: '',
  admin_enters: '',
}

function sso(over: Record<string, unknown> = {}) {
  return {
    configured: true,
    enabled: false,
    preset: 'entra',
    provider_type: 'entra',
    tenant_id: 'contoso.onmicrosoft.com',
    issuer: null,
    client_id: 'abc',
    display_name: 'Contoso',
    allowed_email_domains: ['contoso.com'],
    has_client_secret: true,
    vault_key_configured: true,
    updated_at: null,
    updated_by: null,
    idp_registration: { entra: registration, okta: registration, generic: registration },
    ...over,
  }
}

const SYNC_REPORT = {
  groups: { state: 'ok', summary: 'Syncing.' },
  people: { state: 'ok', summary: 'Reading.' },
}

function okta(over: Record<string, unknown> = {}) {
  return {
    enabled: false,
    domain: 'acme.okta.com',
    client_id: 'cid',
    group_prefix: '',
    groups: [],
    membership_mode: 'user',
    admin_group: '',
    key_present: true,
    public_jwk: null,
    vault_ready: true,
    bound_users: 3,
    conflicts: 0,
    per_user_problems: 0,
    not_eligible_users: 0,
    okta_memberships: 0,
    last_success_at: null,
    last_failure_at: null,
    last_failure_outcome: null,
    it_request: 'request',
    sync_report: SYNC_REPORT,
    ...over,
  }
}

function entra(over: Record<string, unknown> = {}) {
  return {
    enabled: false,
    tenant_id: '11111111-2222-3333-4444-555555555555',
    client_id: 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
    group_prefix: '',
    admin_group: '',
    secret_present: true,
    vault_ready: true,
    bound_users: 1,
    conflicts: 0,
    per_user_problems: 0,
    not_eligible_users: 0,
    entra_memberships: 0,
    last_success_at: null,
    last_failure_at: null,
    last_failure_outcome: null,
    it_request: 'request',
    sync_report: SYNC_REPORT,
    ...over,
  }
}

function google(over: Record<string, unknown> = {}) {
  const env = {
    active: false,
    enabled: false,
    subject: '',
    sa_email: '',
    group_prefix: '',
    admin_group: '',
  }
  return {
    managed: true,
    enabled: false,
    subject: 'admin@example.com',
    sa_email: '',
    group_prefix: '',
    admin_group: '',
    key_present: true,
    key_client_email: 'agnes@project.iam.gserviceaccount.com',
    vault_ready: true,
    synced_users: 2,
    google_memberships: 0,
    last_success_at: null,
    last_failure_at: null,
    last_failure_outcome: null,
    it_request: 'request',
    sync_report: SYNC_REPORT,
    ...over,
    environment: { ...env, ...(over.environment as object) },
  }
}

function apiWith(routes: Record<string, unknown>, extra: Record<string, unknown> = {}) {
  const all: Record<string, unknown> = { [`GET ${ENTRA}`]: PG, ...routes }
  const pick = (m: string) =>
    vi.fn((path: string) => Promise.resolve(all[`${m} ${path}`] ?? fail(404, 'nope')))
  return {
    GET: pick('GET'),
    PUT: pick('PUT'),
    POST: pick('POST'),
    DELETE: pick('DELETE'),
    ...extra,
  }
}

const SSO = '/api/admin/sso/config'
const OKTA = '/api/admin/group-sources/okta'
const ENTRA = '/api/admin/group-sources/entra'
const GOOGLE = '/api/admin/group-sources/google'
const PG = fail(501, 'This feature requires the Postgres backend')

function enabledSave(cardId: string): HTMLElement {
  const saves = within(document.getElementById(cardId) as HTMLElement).getAllByRole('button', {
    name: 'Save',
  })
  const enabled = saves.filter((button) => !(button as HTMLButtonElement).disabled)
  expect(enabled).toHaveLength(1)
  return enabled[0] as HTMLElement
}

async function open(cardId: string) {
  const toggle = await waitFor(() =>
    within(document.getElementById(cardId) as HTMLElement).getByRole('button', {
      name: /^(Set up|Manage)$/,
    }),
  )
  await userEvent.click(toggle)
}

describe('signOn connections', () => {
  it('shows a calm note on a server without Postgres', async () => {
    renderIn(apiWith({ [`GET ${SSO}`]: PG, [`GET ${OKTA}`]: PG }))
    await waitFor(() => expect(screen.getAllByText('Not available on this server')).toHaveLength(3))
    expect(
      screen.getAllByText(
        'Needs the full server setup (a Postgres database). Ask whoever runs Agnes.',
      ),
    ).toHaveLength(3)
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.queryByText('Still on the classic settings page for now')).toBeNull()
  })

  it('does not call saved company sign-on working until a test passes', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: ok(sso()),
      [`GET ${OKTA}`]: PG,
      'POST /api/admin/sso/test-config': ok({ ok: true, issuer: 'https://login.example.com' }),
    })
    renderIn(api)
    expect(await screen.findByText('Saved, not switched on')).toBeInTheDocument()
    await open('card-sso-section')
    await userEvent.click(screen.getByRole('button', { name: 'Test settings' }))
    expect(await screen.findByText(/Agnes reached your identity provider/)).toBeInTheDocument()
    expect(screen.getByText('Working')).toBeInTheDocument()
  })

  it('asks for the secret and blocks the test when it is missing', async () => {
    renderIn(
      apiWith({ [`GET ${SSO}`]: ok(sso({ has_client_secret: false })), [`GET ${OKTA}`]: PG }),
    )
    expect(await screen.findByText('Client secret missing')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Test settings' })).toBeDisabled()
  })

  it('saves a changed field and holds new settings until all are filled in', async () => {
    const put = ok(sso())
    const api = apiWith({ [`GET ${SSO}`]: ok(sso()), [`PUT ${SSO}`]: put, [`GET ${OKTA}`]: PG })
    renderIn(api)
    const input = await screen.findByLabelText('Application (client) ID')
    await open('card-sso-section')
    await userEvent.clear(input)
    await userEvent.type(input, 'new-id')
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' })[1] as HTMLElement)
    expect(await screen.findByText('Saved.')).toBeInTheDocument()
    expect(api.PUT).toHaveBeenCalledWith(
      SSO,
      expect.objectContaining({ body: expect.objectContaining({ client_id: 'new-id' }) }),
    )
  })

  it('holds a first save until the required settings are there', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: ok(
        sso({
          configured: false,
          tenant_id: null,
          client_id: null,
          display_name: null,
          allowed_email_domains: [],
          has_client_secret: false,
          preset: null,
        }),
      ),
      [`GET ${OKTA}`]: PG,
    })
    renderIn(api)
    expect(await screen.findByText('Not set up')).toBeInTheDocument()
    await open('card-sso-section')
    const input = screen.getByLabelText('Directory (tenant) ID')
    await userEvent.type(input, 'contoso.onmicrosoft.com')
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' })[0] as HTMLElement)
    expect(await screen.findByText(/Not saved yet|not saved yet/)).toBeInTheDocument()
    expect(api.PUT).not.toHaveBeenCalled()
  })

  it('removes the secret after confirmation and shows the server reason when refused', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: ok(sso()),
      [`GET ${OKTA}`]: PG,
      'DELETE /api/admin/sso/client-secret': fail(422, 'last_login_door: no other way to sign in'),
    })
    renderIn(api)
    await screen.findByText(/Saved, not switched on|On, not tested/)
    await open('card-sso-section')
    await userEvent.click(screen.getByRole('button', { name: 'Remove key…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove key' }))
    expect(await screen.findByText('no other way to sign in')).toBeInTheDocument()
  })

  it('deletes the settings only after confirming', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: ok(sso()),
      [`GET ${OKTA}`]: PG,
      [`DELETE ${SSO}`]: ok(undefined),
    })
    renderIn(api)
    await screen.findByText(/Saved, not switched on|On, not tested/)
    await open('card-sso-section')
    await userEvent.click(screen.getByRole('button', { name: 'Delete these settings…' }))
    expect(api.DELETE).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Delete settings' }))
    expect(await screen.findByText('Deleted. Company sign-on is off.')).toBeInTheDocument()
  })

  it('reports Okta setup steps and a failed test in plain words', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: PG,
      [`GET ${OKTA}`]: ok(okta()),
      [`POST ${OKTA}/test`]: ok({
        ok: false,
        enabled: false,
        error_code: 'client_rejected',
        hint: 'Okta rejected the client.',
        okta_user_id: '',
        login: '',
        groups: [],
      }),
    })
    renderIn(api)
    expect(await screen.findByText('Ready, switched off')).toBeInTheDocument()
    await open('card-group-sources-section')
    await userEvent.click(screen.getByRole('button', { name: 'Test with my login' }))
    expect(await screen.findByText(/Okta rejected the client/)).toBeInTheDocument()
    expect(screen.getByText('Test failed')).toBeInTheDocument()
  })

  it('reports groups and people on the Okta card', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: PG,
      [`GET ${OKTA}`]: ok(
        okta({
          sync_report: {
            groups: { state: 'ok', summary: 'Syncing.' },
            people: {
              state: 'missing_permission',
              summary: 'Okta refused the read. Groups and imports keep working.',
              missing_permission: 'okta.users.read',
              where_to_grant: 'Applications → the Agnes app → Okta API Scopes → Grant',
            },
          },
        }),
      ),
    })
    renderIn(api)
    await open('card-group-sources-section')
    expect(await screen.findByText('Syncing.')).toBeInTheDocument()
    expect(
      screen.getByText(/Okta refused the read\. Groups and imports keep working\./),
    ).toBeInTheDocument()
    expect(screen.getByText(/okta\.users\.read: Applications/)).toBeInTheDocument()
    expect(screen.getByText('People')).toBeInTheDocument()
  })

  it('shows only the Groups part on the Okta card while the People section is off', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: PG,
      [`GET ${OKTA}`]: ok(
        okta({ sync_report: { groups: { state: 'ok', summary: 'Syncing.' }, people: null } }),
      ),
    })
    renderIn(api)
    await open('card-group-sources-section')
    expect(await screen.findByText('Syncing.')).toBeInTheDocument()
    expect(screen.queryByText('People')).not.toBeInTheDocument()
  })

  it('saves the Okta admin group by ID without touching the other settings', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: PG,
      [`GET ${OKTA}`]: ok(okta()),
      [`PUT ${OKTA}/config`]: ok(okta({ admin_group: '00gADMIN' })),
    })
    renderIn(api)
    await screen.findByText('Ready, switched off')
    await open('card-group-sources-section')
    await userEvent.type(screen.getByLabelText('Admin group'), '00gADMIN')
    await userEvent.click(enabledSave('card-group-sources-section'))
    await waitFor(() =>
      expect(api.PUT).toHaveBeenCalledWith(
        `${OKTA}/config`,
        expect.objectContaining({
          body: expect.objectContaining({ domain: 'acme.okta.com', admin_group: '00gADMIN' }),
        }),
      ),
    )
  })

  it('warns in the Okta test when the admin group cannot be read', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: PG,
      [`GET ${OKTA}`]: ok(okta({ admin_group: '00gADMIN' })),
      [`POST ${OKTA}/test`]: ok({
        ok: true,
        enabled: false,
        error_code: '',
        hint: '',
        okta_user_id: '00u1',
        login: 'admin@example.com',
        groups: [],
        admin_group: {
          id: '00gADMIN',
          name: '',
          member_count: null,
          readable: false,
          login_is_member: false,
          error_code: 'admin_group_not_read',
          hint: 'This group is not among the groups Agnes reads.',
        },
      }),
    })
    renderIn(api)
    await screen.findByText('Ready, switched off')
    await open('card-group-sources-section')
    await userEvent.click(screen.getByRole('button', { name: 'Test with my login' }))
    expect(await screen.findByText('Test failed')).toBeInTheDocument()
  })

  it('saves the Entra admin group by object ID and warns when the test skips it', async () => {
    const group = '99999999-8888-7777-6666-555555555555'
    const api = apiWith({
      [`GET ${SSO}`]: PG,
      [`GET ${OKTA}`]: PG,
      [`GET ${ENTRA}`]: ok(entra()),
      [`PUT ${ENTRA}/config`]: ok(entra({ admin_group: group })),
      [`POST ${ENTRA}/test`]: ok({
        ok: true,
        enabled: false,
        error_code: '',
        hint: '',
        entra_user_id: 'oid-1',
        login: 'admin@example.com',
        groups: [],
        admin_group: {
          id: group,
          name: 'Agnes admins',
          member_count: null,
          readable: false,
          login_is_member: true,
          error_code: 'admin_group_skipped',
          hint: 'The group prefix skips this group.',
        },
      }),
    })
    renderIn(api)
    await screen.findByText('Ready, switched off')
    await open('card-entra-group-source-section')
    await userEvent.type(screen.getByLabelText('Admin group'), group)
    await userEvent.click(enabledSave('card-entra-group-source-section'))
    await waitFor(() =>
      expect(api.PUT).toHaveBeenCalledWith(
        `${ENTRA}/config`,
        expect.objectContaining({
          body: expect.objectContaining({ tenant_id: entra().tenant_id, admin_group: group }),
        }),
      ),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Test with my login' }))
    expect(await screen.findByText('Test failed')).toBeInTheDocument()
  })

  it('reports Entra setup steps, keeps the secret write-only and shows a failed test in plain words', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: PG,
      [`GET ${OKTA}`]: PG,
      [`GET ${ENTRA}`]: ok(entra()),
      [`POST ${ENTRA}/test`]: ok({
        ok: false,
        enabled: false,
        error_code: 'permission_missing',
        hint: 'Grant the application permissions.',
        entra_user_id: '',
        login: '',
        groups: [],
      }),
    })
    renderIn(api)
    expect(await screen.findByText('Ready, switched off')).toBeInTheDocument()
    await open('card-entra-group-source-section')
    expect(screen.queryByDisplayValue(/secret/i)).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Test with my login' }))
    expect(await screen.findByText(/Grant the application permissions/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Switch group sync on' })).toBeEnabled()
  })

  it('hides the Google card while its switch is off', async () => {
    const api = apiWith({ [`GET ${SSO}`]: PG, [`GET ${OKTA}`]: PG })
    renderIn(api, {
      ...DATA,
      settings: [{ key: 'features.google_group_source', value: false }],
    } as unknown as SettingsResponse)
    await waitFor(() => expect(screen.getAllByText('Not available on this server')).toHaveLength(3))
    expect(document.getElementById('card-google-group-source-section')).toBeNull()
    expect(api.GET.mock.calls.map(([path]) => path)).not.toContain(GOOGLE)
  })

  it('shows Google settings from the environment and states what switching off removes', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: PG,
      [`GET ${OKTA}`]: PG,
      [`GET ${GOOGLE}`]: ok(
        google({
          managed: false,
          enabled: true,
          subject: '',
          key_present: false,
          key_client_email: null,
          google_memberships: 5,
          environment: { active: true, enabled: true, subject: 'env-admin@example.com' },
        }),
      ),
      [`PUT ${GOOGLE}/state`]: ok({ enabled: false, removed_memberships: 5, test: null }),
    })
    renderIn(api)
    expect(await screen.findByText('On (environment variables)')).toBeInTheDocument()
    await open('card-google-group-source-section')
    expect(screen.getByDisplayValue('env-admin@example.com')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Switch group sync off…' }))
    expect(screen.getByText(/5 group memberships/)).toBeInTheDocument()
    expect(screen.getByText(/no longer limits who can sign in/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Switch off' }))
    expect(
      await screen.findByText(/5 group memberships that came from Google removed/),
    ).toBeInTheDocument()
  })

  it('asks for a key first and blocks the Okta test', async () => {
    renderIn(
      apiWith({
        [`GET ${SSO}`]: PG,
        [`GET ${OKTA}`]: ok(okta({ key_present: false, client_id: '' })),
      }),
    )
    expect(await screen.findByText('Setup unfinished')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Test with my login' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Create signing key' })).toBeEnabled()
  })

  it('confirms before switching Okta sync off and points conflicts to classic settings', async () => {
    const api = apiWith({
      [`GET ${SSO}`]: PG,
      [`GET ${OKTA}`]: ok(okta({ enabled: true, conflicts: 2 })),
      [`PUT ${OKTA}/state`]: ok({ enabled: false, removed_memberships: 4, test: null }),
    })
    renderIn(api)
    expect(await screen.findByText('On')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Manage' }))
    expect(screen.getByText(/2 identity conflicts/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Switch group sync off…' }))
    expect(api.PUT).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Switch off' }))
    expect(await screen.findByText(/4 group memberships/)).toBeInTheDocument()
  })

  it('treats an unexpected failure as an error, not as a Postgres note', async () => {
    renderIn(apiWith({ [`GET ${SSO}`]: fail(500, 'boom'), [`GET ${OKTA}`]: PG }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't load company sign-on")
    expect(new ApiError('x', 500)).toBeInstanceOf(Error)
  })

  it('does not let settings be filled in when the server cannot store secrets', async () => {
    renderIn(
      apiWith({
        [`GET ${SSO}`]: ok(sso({ configured: false, vault_key_configured: false })),
        [`GET ${OKTA}`]: PG,
      }),
    )
    expect(await screen.findByText("Can't be set up yet")).toBeInTheDocument()
    expect(screen.getByText(/can't store the client secret yet/)).toBeInTheDocument()
    expect(screen.queryByLabelText('Application (client) ID')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Okta' })).toBeNull()
  })

  it('names the SSO domain list apart from the page-wide one and explains the Microsoft options', async () => {
    renderIn(apiWith({ [`GET ${SSO}`]: ok(sso()), [`GET ${OKTA}`]: PG }))
    expect(
      await screen.findByLabelText('Email domains this login is trusted for'),
    ).toBeInTheDocument()
    expect(screen.getByText(/built-in Microsoft sign-in/)).toBeInTheDocument()
  })

  it('shows no action buttons on a server without Postgres', async () => {
    renderIn(apiWith({ [`GET ${SSO}`]: PG, [`GET ${OKTA}`]: PG }))
    await waitFor(() => expect(screen.getAllByText(/Ask whoever runs Agnes/)).toHaveLength(2))
    expect(screen.queryByRole('button', { name: /Test|Save|Switch|Create/ })).toBeNull()
  })

  it('keeps the selected Okta read mode enabled so it does not look disabled', async () => {
    renderIn(apiWith({ [`GET ${SSO}`]: PG, [`GET ${OKTA}`]: ok(okta()) }))
    await screen.findByText('Ready, switched off')
    const selected = screen.getByText("Each person's groups").closest('button') as HTMLElement
    expect(selected).toHaveAttribute('aria-pressed', 'true')
    expect(selected).toBeEnabled()
  })
})
