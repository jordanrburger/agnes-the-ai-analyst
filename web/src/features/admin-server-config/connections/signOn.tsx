import { AppLink } from '../../../patterns/AppLink'
import { Button, FileUpload } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError, unwrap } from '../../../api/errors'
import type { components } from '../../../api/schema'
import { useBrand } from '../../../brand'
import { ConfirmAction } from '../../../patterns/ConfirmAction'
import type { ConnectionTone } from '../../../patterns/ConnectionCard'
import { TrackedConnectionCard, WriteControls, valueOf, type ConnectionModule } from './shared'
import { StateView } from '../../../patterns/StateView'
import { copyText } from '../../../patterns/useCopy'
import { Timestamp } from '../../../patterns'
import { partFacts } from '../../admin-directory/syncParts'
import { pluralWord, pluralize } from '../../../patterns/pluralize'
import { GOOGLE_GROUP_SOURCE_QUERY_KEY } from '../api'

type SsoConfig = components['schemas']['SsoConfigStatus']
type OktaStatus = components['schemas']['OktaSourceStatus']
type OktaTest = components['schemas']['OktaTestResult']
type OktaBinding = components['schemas']['OktaBinding']
type EntraStatus = components['schemas']['EntraSourceStatus']
type EntraTest = components['schemas']['EntraTestResult']
type GoogleStatus = components['schemas']['GoogleSourceStatus']
type GoogleTest = components['schemas']['GoogleTestResult']
type AdminGroupReport = components['schemas']['AdminGroupReport']

const postgresOnly = (brandName: string): string =>
  `Needs the full server setup (a Postgres database). Ask whoever runs ${brandName}.`
const NO_VAULT =
  "The server can't store secrets yet. Ask whoever runs it to set up the secrets vault."

export function isPostgresOnly(err: unknown): boolean {
  return err instanceof ApiError && (err.status === 501 || /postgres/i.test(err.message))
}

function plain(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err)
  if (/vault_key_not_configured/.test(raw)) return NO_VAULT
  if (/^HTTP \d+$/.test(raw)) return 'The server could not do that. Try again.'
  return raw.replace(/^[a-z][a-z_]*:\s+/, '')
}

type Msg = { ok: boolean; text: string } | null

function Message({ msg }: { msg: Msg }) {
  return (
    <p className={msg?.ok === false ? 'settings__error' : 'connection__result'} role="status">
      {msg?.text}
    </p>
  )
}

function Actions({ children }: { children: ReactNode }) {
  return <div className="connection__test">{children}</div>
}

function CalmCard({ id, title, about }: { id: string; title: string; about: string }) {
  const brand = useBrand()
  return (
    <TrackedConnectionCard
      id={id}
      ready={false}
      title={title}
      about={about}
      status={{ tone: 'off', text: 'Not available on this server' }}
      defaultOpen
      note={<p>{postgresOnly(brand.full)}</p>}
    />
  )
}

const SSO_ID = 'card-sso-section'
const SSO_TITLE = 'Company sign-on (SSO)'
const SSO_ABOUT =
  "Let people sign in with your company's own login (Microsoft Entra, Okta or another OpenID Connect provider). Only people whose email is on the domains listed here can use it."
const SSO_KEY = ['server-config', 'sso-config']

const PRESETS = [
  { id: 'entra', label: 'Microsoft Entra' },
  { id: 'okta', label: 'Okta' },
  { id: 'generic', label: 'Other (OpenID Connect)' },
]

interface SsoValues {
  preset: string
  tenant_id: string
  issuer: string
  client_id: string
  display_name: string
  domains: string
}

const parseDomains = (s: string) =>
  s
    .split(',')
    .map((d) => d.trim())
    .filter(Boolean)

function valuesOf(cfg: SsoConfig): SsoValues {
  return {
    preset: cfg.preset ?? 'entra',
    tenant_id: cfg.tenant_id ?? '',
    issuer: cfg.issuer ?? '',
    client_id: cfg.client_id ?? '',
    display_name: cfg.display_name ?? '',
    domains: cfg.allowed_email_domains.join(', '),
  }
}

function missingOf(v: SsoValues): string[] {
  const out: string[] = []
  if (v.preset === 'entra') {
    if (!v.tenant_id.trim()) out.push('the directory (tenant) ID')
  } else if (!v.issuer.trim()) out.push('the issuer URL')
  if (!v.client_id.trim()) out.push('the application (client) ID')
  if (!v.display_name.trim()) out.push('the button label')
  if (!parseDomains(v.domains).length) out.push('at least one allowed email domain')
  return out
}

function ssoBody(v: SsoValues, enabled: boolean) {
  return {
    preset: v.preset,
    tenant_id: v.preset === 'entra' ? v.tenant_id.trim() || null : null,
    issuer: v.preset === 'entra' ? null : v.issuer.trim() || null,
    client_id: v.client_id.trim(),
    display_name: v.display_name.trim(),
    allowed_email_domains: parseDomains(v.domains),
    enabled,
  }
}

function SsoConnection({ api }: { api: ApiClient }) {
  const brand = useBrand()
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: SSO_KEY,
    queryFn: () => unwrap(api.GET('/api/admin/sso/config')),
    retry: false,
  })
  const [draft, setDraft] = useState<Partial<SsoValues>>({})
  const [msg, setMsg] = useState<Msg>(null)
  const [asking, setAsking] = useState<'off' | 'delete' | null>(null)
  const [busy, setBusy] = useState(false)

  if (query.isError && isPostgresOnly(query.error))
    return <CalmCard id={SSO_ID} title={SSO_TITLE} about={SSO_ABOUT} />
  const cfg = query.data
  if (!cfg) {
    return query.isError ? (
      <p className="settings__error" role="alert">
        Couldn't load company sign-on. Reload the page to try again.
      </p>
    ) : (
      <StateView state="loading" message="Loading company sign-on…" />
    )
  }

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['server-config'] })
  const base = valuesOf(cfg)
  const shown: SsoValues = { ...base, ...draft }
  const secretSet = cfg.has_client_secret
  const vaultOk = cfg.vault_key_configured
  const ready = cfg.configured && secretSet
  const registration = cfg.idp_registration[shown.preset]

  const commit = async (next: Partial<SsoValues>): Promise<string> => {
    const merged = { ...draft, ...next }
    const missing = missingOf({ ...base, ...merged })
    if (missing.length) {
      setDraft(merged)
      return `Noted, but not saved yet. Still needed: ${missing.join(', ')}.`
    }
    try {
      await unwrap(
        api.PUT('/api/admin/sso/config', { body: ssoBody({ ...base, ...merged }, cfg.enabled) }),
      )
    } catch (err) {
      throw new Error(plain(err), { cause: err })
    }
    setDraft({})
    await refresh()
    return 'Sign-on settings saved.'
  }

  const run = async (action: () => Promise<string>) => {
    setBusy(true)
    setMsg(null)
    try {
      setMsg({ ok: true, text: await action() })
    } catch (err) {
      setMsg({ ok: false, text: plain(err) })
    } finally {
      setBusy(false)
      setAsking(null)
    }
  }

  const setOffered = (enabled: boolean) =>
    run(async () => {
      await unwrap(api.PUT('/api/admin/sso/config', { body: ssoBody(base, enabled) }))
      await refresh()
      return enabled
        ? 'Switched on. The sign-in button now shows on the login page.'
        : 'Switched off. The sign-in button no longer shows.'
    })

  let status: { tone: ConnectionTone; text: string }
  if (!vaultOk) status = { tone: 'warn', text: "Can't be set up yet" }
  else if (!cfg.configured) status = { tone: 'off', text: 'Not set up' }
  else if (!secretSet)
    status = cfg.enabled
      ? { tone: 'bad', text: 'Secret missing, sign-in is down' }
      : { tone: 'warn', text: 'Client secret missing' }
  else if (cfg.enabled) status = { tone: 'off', text: 'On, not tested' }
  else status = { tone: 'off', text: 'Saved, not switched on' }

  const noteLines = [
    !vaultOk &&
      `This server can't store the client secret yet, so company sign-on can't work. Ask whoever runs ${brand.full} to set up the secrets vault (AGNES_VAULT_KEY).`,
    vaultOk &&
      cfg.configured &&
      !secretSet &&
      'Next: add the client secret you got from your identity provider.',
    vaultOk &&
      cfg.configured &&
      secretSet &&
      !cfg.enabled &&
      'Next: run the test, then switch sign-in on.',
    `This is your company's own login, set up here for your organisation. The "Microsoft" option under "How people sign in" in Essentials is ${brand.full}'s built-in Microsoft sign-in: a single Entra directory that is configured on the server itself.`,
  ].filter(Boolean) as string[]

  const locator =
    shown.preset === 'entra'
      ? {
          label: 'Directory (tenant) ID',
          value: shown.tenant_id,
          placeholder: 'A GUID or a verified domain, e.g. fabrikam.onmicrosoft.com',
          key: 'tenant_id' as const,
        }
      : {
          label: 'Issuer URL',
          value: shown.issuer,
          placeholder: 'https://example.okta.com',
          key: 'issuer' as const,
        }

  return (
    <TrackedConnectionCard
      id={SSO_ID}
      ready={ready}
      title={SSO_TITLE}
      about={SSO_ABOUT}
      status={status}
      note={
        <WriteControls>
          {noteLines.map((n) => (
            <p key={n}>{n}</p>
          ))}
          {vaultOk && (
            <>
              <p className="settings__label tw:mt-3">Identity provider</p>
              <Actions>
                {PRESETS.map((p) => (
                  <Button
                    key={p.id}
                    size="small"
                    variant={shown.preset === p.id ? 'primary' : 'secondary'}
                    aria-pressed={shown.preset === p.id}
                    disabled={busy}
                    onClick={() => void run(() => commit({ preset: p.id }))}
                  >
                    {p.label}
                  </Button>
                ))}
              </Actions>
              <p className="settings__hint tw:mb-3">
                Ask your identity provider's admin to register a web app with the redirect address
                below, then send you its IDs and a client secret.
              </p>
              {cfg.configured && (
                <Actions>
                  {cfg.enabled ? (
                    <Button
                      size="small"
                      variant="secondary"
                      disabled={busy}
                      onClick={() => setAsking('off')}
                    >
                      Switch sign-in off
                    </Button>
                  ) : (
                    <Button
                      size="small"
                      variant="secondary"
                      disabled={busy}
                      disabledReason={secretSet ? undefined : 'Save the client secret first.'}
                      onClick={() => void setOffered(true)}
                    >
                      Offer sign-in on the login page
                    </Button>
                  )}
                  {ready && (
                    <Button size="small" variant="secondary" asChild>
                      <AppLink href="/auth/sso/login?mode=test" external>
                        Try a real sign-in
                      </AppLink>
                    </Button>
                  )}
                  <Button
                    size="small"
                    variant="inline"
                    disabled={busy}
                    onClick={() => setAsking('delete')}
                  >
                    Delete these settings…
                  </Button>
                </Actions>
              )}
            </>
          )}
          <Message msg={msg} />
          <ConfirmAction
            open={asking === 'off'}
            title="Switch sign-in off?"
            body="The company sign-in button disappears from the login page. Settings and linked accounts stay."
            confirmLabel="Switch off"
            busyLabel="Switching off…"
            busy={busy}
            onCancel={() => setAsking(null)}
            onConfirm={() => void setOffered(false)}
          />
          <ConfirmAction
            open={asking === 'delete'}
            title="Delete the company sign-on settings?"
            body="The settings and the client secret are removed and the sign-in button disappears. Accounts that already signed in this way stay linked."
            confirmLabel="Delete settings"
            busyLabel="Deleting…"
            busy={busy}
            onCancel={() => setAsking(null)}
            onConfirm={() =>
              void run(async () => {
                await unwrap(api.DELETE('/api/admin/sso/config'))
                setDraft({})
                await refresh()
                return 'Deleted. Company sign-on is off.'
              })
            }
          />
        </WriteControls>
      }
      facts={
        registration
          ? [
              { label: 'Redirect address', value: <code>{registration.redirect_uri}</code> },
              { label: 'App type', value: registration.app_type },
              { label: 'Scopes', value: <code>{registration.scopes}</code> },
            ]
          : undefined
      }
      fields={
        !vaultOk
          ? undefined
          : [
              {
                label: locator.label,
                value: locator.value,
                placeholder: locator.placeholder,
                onSave: (v) =>
                  commit(locator.key === 'tenant_id' ? { tenant_id: v } : { issuer: v }),
              },
              {
                label: 'Application (client) ID',
                value: shown.client_id,
                onSave: (v) => commit({ client_id: v }),
              },
              {
                label: 'Sign-in button label',
                value: shown.display_name,
                placeholder: 'Just the name, e.g. Okta, shown as "Sign in with Okta"',
                onSave: (v) => commit({ display_name: v }),
              },
              {
                label: 'Email domains this login is trusted for',
                value: shown.domains,
                placeholder: 'fabrikam.com, partners.fabrikam.com',
                hint: 'A separate list from "Who can sign in" above. Only add domains your identity provider is entitled to vouch for.',
                onSave: (v) => commit({ domains: v }),
              },
            ]
      }
      keyField={
        !vaultOk
          ? undefined
          : {
              label: 'Client secret',
              stored: secretSet,
              placeholder: secretSet
                ? 'Paste a new secret to replace it'
                : 'Paste the client secret',
              hint: cfg.configured ? undefined : 'Save the settings above first.',
              validate: () => (cfg.configured ? undefined : 'Save the settings above first.'),
              onSave: async (value) => {
                try {
                  await unwrap(api.PUT('/api/admin/sso/client-secret', { body: { value } }))
                } catch (err) {
                  throw new Error(plain(err), { cause: err })
                }
                await refresh()
                return 'Saved. Testing it now…'
              },
              onRemove: async () => {
                try {
                  await unwrap(api.DELETE('/api/admin/sso/client-secret'))
                } catch (err) {
                  throw new Error(plain(err), { cause: err })
                }
                await refresh()
                return 'Secret removed.'
              },
              removeNote:
                'The sign-in button disappears from the login page until a new secret is added.',
            }
      }
      test={{
        label: 'Test settings',
        blockedReason: !vaultOk
          ? 'Needs the secrets vault first.'
          : !cfg.configured
            ? 'Save the settings first.'
            : !secretSet
              ? 'Add the client secret first.'
              : undefined,
        run: async () => {
          try {
            const r = await unwrap(api.POST('/api/admin/sso/test-config'))
            return r.ok
              ? {
                  ok: true,
                  text: `${brand.full} reached your identity provider (${r.issuer ?? 'ok'}).`,
                }
              : { ok: false, text: plain(r.error ?? 'The test failed.') }
          } catch (err) {
            return { ok: false, text: plain(err) }
          }
        },
      }}
    />
  )
}

const OKTA_ID = 'card-group-sources-section'
const OKTA_TITLE = 'Okta group sync'
const oktaAbout = (brandName: string): string =>
  `Copy each person's groups from Okta into ${brandName}, so access follows the groups you already manage. Groups are refreshed every 15 minutes. Sign-in doesn't change.`
const OKTA_KEY = ['server-config', 'okta-group-source']

function withAdminGroup(
  text: string,
  login: string,
  admin: AdminGroupReport | null | undefined,
): { ok: boolean; text: string } {
  if (!admin) return { ok: true, text }
  if (admin.readable === false)
    return {
      ok: false,
      text: `${text} The admin group ${admin.id} cannot be read, so nobody gets Admin from it. ${admin.hint}`,
    }
  const who = admin.login_is_member ? `${login} is in it.` : `${login} is not in it.`
  return { ok: true, text: `${text} Admin group ${admin.name || admin.id}: ${who}` }
}

function describeOktaTest(t: OktaTest): { ok: boolean; text: string } {
  if (!t.ok)
    return { ok: false, text: t.hint || 'Okta did not accept the test. Check the settings.' }
  const n = t.groups.length
  const base = `${t.login} is in ${pluralize(n, 'group')}.`
  const skipped = t.groups.filter((g) => !g.mirrored).length
  return withAdminGroup(
    skipped ? `${base} ${skipped} would be skipped.` : base,
    t.login,
    t.admin_group,
  )
}

function OktaConflicts({
  api,
  count,
  onChange,
}: {
  api: ApiClient
  count: number
  onChange: () => Promise<void>
}) {
  const queryClient = useQueryClient()
  const [unlinking, setUnlinking] = useState<OktaBinding | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<Msg>(null)
  const query = useQuery({
    queryKey: ['server-config', 'okta-conflicts', count],
    queryFn: async () =>
      (
        await unwrap(
          api.GET('/api/admin/group-sources/okta/bindings', {
            params: { query: { only_conflicts: true } },
          }),
        )
      ).bindings,
  })

  const unlink = async (binding: OktaBinding) => {
    setBusy(true)
    setMsg(null)
    try {
      await unwrap(
        api.DELETE('/api/admin/group-sources/okta/bindings/{user_id}', {
          params: { path: { user_id: binding.user_id } },
        }),
      )
      await Promise.all([
        onChange(),
        queryClient.invalidateQueries({ queryKey: ['server-config', 'okta-conflicts'] }),
      ])
      setMsg({
        ok: true,
        text: `Unlinked ${binding.email}. Its Okta groups return at the next refresh.`,
      })
    } catch (err) {
      setMsg({ ok: false, text: plain(err) })
    } finally {
      setBusy(false)
      setUnlinking(null)
    }
  }

  return (
    <>
      <p className="settings__error">
        {count} identity {pluralWord(count, 'conflict')}: an Okta user is linked to a different
        account. Unlink the account so it is matched again at the next refresh.
      </p>
      {query.isPending ? (
        <StateView state="loading" message="Loading identity conflicts…" />
      ) : query.isError ? (
        <p className="settings__error">
          Couldn't load the conflicts. Reload the page to try again.
        </p>
      ) : (
        <ul>
          {query.data.map((b) => (
            <li key={b.user_id}>
              {b.email}
              {b.last_outcome ? ` (${b.last_outcome})` : ''}{' '}
              {b.external_id && (
                <Button
                  size="small"
                  variant="danger"
                  disabled={busy}
                  onClick={() => setUnlinking(b)}
                >
                  Unlink
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      <Message msg={msg} />
      <ConfirmAction
        open={unlinking !== null}
        title="Unlink this account from Okta?"
        body="Its Okta memberships are removed until the next refresh."
        confirmLabel="Unlink"
        busyLabel="Unlinking…"
        busy={busy}
        onCancel={() => setUnlinking(null)}
        onConfirm={() => unlinking && void unlink(unlinking)}
      />
    </>
  )
}

function OktaConnection({ api }: { api: ApiClient }) {
  const brand = useBrand()
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: OKTA_KEY,
    queryFn: () => unwrap(api.GET('/api/admin/group-sources/okta')),
    retry: false,
  })
  const [msg, setMsg] = useState<Msg>(null)
  const [asking, setAsking] = useState<'off' | 'key' | null>(null)
  const [busy, setBusy] = useState(false)

  if (query.isError && isPostgresOnly(query.error))
    return <CalmCard id={OKTA_ID} title={OKTA_TITLE} about={oktaAbout(brand.full)} />
  const s: OktaStatus | undefined = query.data
  if (!s) {
    return query.isError ? (
      <p className="settings__error" role="alert">
        Couldn't load Okta group sync. Reload the page to try again.
      </p>
    ) : (
      <StateView state="loading" message="Loading Okta group sync…" />
    )
  }

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['server-config'] })
  const ready = !!s.domain && !!s.client_id && s.key_present
  const groupMode = s.membership_mode === 'group'

  const saveConfig = async (patch: {
    domain?: string
    client_id?: string
    group_prefix?: string
    groups?: string[]
    membership_mode?: string
    admin_group?: string
  }): Promise<string> => {
    const body = {
      domain: s.domain,
      client_id: s.client_id,
      group_prefix: s.group_prefix,
      ...patch,
    }
    if (!body.domain.trim()) throw new Error('Enter the Okta domain first.')
    try {
      await unwrap(api.PUT('/api/admin/group-sources/okta/config', { body }))
    } catch (err) {
      throw new Error(plain(err), { cause: err })
    }
    await refresh()
    return 'Okta group sync settings saved.'
  }

  const run = async (action: () => Promise<string>) => {
    setBusy(true)
    setMsg(null)
    try {
      setMsg({ ok: true, text: await action() })
    } catch (err) {
      setMsg({ ok: false, text: plain(err) })
    } finally {
      setBusy(false)
      setAsking(null)
    }
  }

  const turnOn = () =>
    run(async () => {
      const r = await unwrap(
        api.PUT('/api/admin/group-sources/okta/state', { body: { enabled: true } }),
      )
      await refresh()
      if (!r.enabled) {
        throw new Error(
          r.test
            ? `Not switched on: ${describeOktaTest(r.test).text}`
            : 'Not switched on. Run the test to see why.',
        )
      }
      return 'Switched on. Groups are copied from Okta every 15 minutes.'
    })

  const turnOff = () =>
    run(async () => {
      const r = await unwrap(
        api.PUT('/api/admin/group-sources/okta/state', { body: { enabled: false } }),
      )
      await refresh()
      return `Switched off. ${r.removed_memberships} group ${pluralWord(r.removed_memberships, 'membership')} that came from Okta removed.`
    })

  const newKey = () =>
    run(async () => {
      await unwrap(api.POST('/api/admin/group-sources/okta/key'))
      await refresh()
      return 'New signing key created. Copy the request for your Okta admin next.'
    })

  const copyRequest = () =>
    run(async () => {
      if (!(await copyText(s.it_request, { copied: null, failed: null })))
        throw new Error('The request could not be copied.')
      return 'Request copied. Send it to your Okta admin.'
    })

  let status: { tone: ConnectionTone; text: string }
  if (s.enabled && s.last_failure_outcome)
    status = { tone: 'bad', text: 'Last group refresh failed' }
  else if (s.enabled) status = { tone: 'ok', text: 'On' }
  else if (s.domain || s.client_id || s.key_present)
    status = ready
      ? { tone: 'off', text: 'Ready, switched off' }
      : { tone: 'warn', text: 'Setup unfinished' }
  else status = { tone: 'off', text: 'Not set up' }

  const noteLines = [
    !s.vault_ready &&
      "The server can't store secrets yet, so a signing key can't be created. Ask whoever runs it to set up the secrets vault.",
    !s.domain && 'Start with your Okta domain, then create a signing key.',
    !!s.domain &&
      !s.key_present &&
      'Next: create a signing key and send the request to your Okta admin.',
    !!s.domain &&
      s.key_present &&
      !s.client_id &&
      'Next: enter the client ID your Okta admin sends back.',
    ready && !s.enabled && 'Next: run the test, then switch group sync on.',
    !s.enabled &&
      s.okta_memberships > 0 &&
      `${s.okta_memberships} memberships that came from Okta remain. Removing them clears them out.`,
    s.per_user_problems > 0 &&
      `${s.per_user_problems} accounts could not be matched to one Okta user.`,
    s.not_eligible_users > 0 &&
      `${s.not_eligible_users} accounts get no Okta groups because they have not signed in with Google or company sign-on recently.`,
  ].filter(Boolean) as string[]

  const facts: { label: string; value: ReactNode }[] = [
    { label: 'Signing key', value: s.key_present ? 'Created' : 'None yet' },
    { label: 'Linked accounts', value: String(s.bound_users) },
  ]
  if (s.last_failure_outcome)
    facts.push({
      label: 'Last failure',
      value: s.last_failure_at ? (
        <>
          <Timestamp value={String(s.last_failure_at)} /> ({s.last_failure_outcome})
        </>
      ) : (
        s.last_failure_outcome
      ),
    })
  else if (s.last_success_at)
    facts.push({ label: 'Last refresh', value: <Timestamp value={String(s.last_success_at)} /> })
  facts.push(...partFacts(s.sync_report, 'Okta').map(({ label, value }) => ({ label, value })))

  return (
    <TrackedConnectionCard
      id={OKTA_ID}
      ready={ready}
      title={OKTA_TITLE}
      about={oktaAbout(brand.full)}
      status={status}
      facts={facts}
      note={
        <WriteControls>
          {noteLines.map((n) => (
            <p key={n}>{n}</p>
          ))}
          {s.conflicts > 0 && <OktaConflicts api={api} count={s.conflicts} onChange={refresh} />}
          <p className="settings__label tw:mt-3">What to read from Okta</p>
          <Actions>
            {[
              { id: 'user', label: "Each person's groups" },
              { id: 'group', label: 'Groups starting with the prefix' },
            ].map((m) => (
              <Button
                key={m.id}
                size="small"
                variant={s.membership_mode === m.id ? 'primary' : 'secondary'}
                aria-pressed={s.membership_mode === m.id}
                disabled={busy}
                disabledReason={s.domain ? undefined : 'Enter the Okta domain first.'}
                onClick={() => {
                  if (s.membership_mode !== m.id)
                    void run(() => saveConfig({ membership_mode: m.id }))
                }}
              >
                {m.label}
              </Button>
            ))}
          </Actions>
          <p className="settings__hint tw:mb-3">
            {groupMode
              ? 'Needs the group prefix below (or group IDs).'
              : 'Needs the Okta app to read users.'}{' '}
            Changing this switches group sync off until you switch it on again.
          </p>
          <Actions>
            <Button
              size="small"
              variant="secondary"
              disabled={busy}
              disabledReason={
                !s.domain
                  ? 'Enter the Okta domain first.'
                  : !s.vault_ready
                    ? 'The secret store is not ready.'
                    : undefined
              }
              onClick={() => (s.key_present ? setAsking('key') : void newKey())}
            >
              {s.key_present ? 'Create a new signing key…' : 'Create signing key'}
            </Button>
            <Button
              size="small"
              variant="secondary"
              disabled={busy}
              disabledReason={s.key_present ? undefined : 'Create a signing key first.'}
              onClick={() => void copyRequest()}
            >
              Copy request for your Okta admin
            </Button>
            {s.enabled ? (
              <Button
                size="small"
                variant="secondary"
                disabled={busy}
                onClick={() => setAsking('off')}
              >
                Switch group sync off…
              </Button>
            ) : (
              <>
                <Button
                  size="small"
                  variant="secondary"
                  disabled={busy}
                  disabledReason={
                    ready ? undefined : 'Enter the domain and client ID, and create a signing key.'
                  }
                  onClick={() => void turnOn()}
                >
                  Switch group sync on
                </Button>
                {s.okta_memberships > 0 && (
                  <Button
                    size="small"
                    variant="inline"
                    disabled={busy}
                    onClick={() => setAsking('off')}
                  >
                    Remove Okta memberships…
                  </Button>
                )}
              </>
            )}
          </Actions>
          <Message msg={msg} />
          <ConfirmAction
            open={asking === 'key'}
            title="Create a new signing key?"
            body="Group sync switches off until your Okta admin has added the new public key to the Okta app."
            confirmLabel="Create new key"
            busyLabel="Creating…"
            busy={busy}
            onCancel={() => setAsking(null)}
            onConfirm={() => void newKey()}
          />
          <ConfirmAction
            open={asking === 'off'}
            title="Switch group sync off?"
            body="Every group membership that came from Okta is removed. The groups and the access they grant stay."
            confirmLabel="Switch off"
            busyLabel="Switching off…"
            busy={busy}
            onCancel={() => setAsking(null)}
            onConfirm={() => void turnOff()}
          />
        </WriteControls>
      }
      fields={[
        {
          label: 'Okta domain',
          value: s.domain,
          placeholder: 'acme.okta.com',
          hint: 'Changing the domain switches group sync off.',
          onSave: (v) => saveConfig({ domain: v }),
        },
        {
          label: 'Okta client ID',
          value: s.client_id,
          hint: 'From your Okta admin, after they add the signing key.',
          onSave: (v) => saveConfig({ client_id: v }),
        },
        {
          label: 'Group name prefix',
          value: s.group_prefix,
          placeholder: 'agnes-',
          hint: 'Optional. Only groups starting with this are copied, and it is left off the group name people see.',
          allowEmpty: true,
          onSave: (v) => saveConfig({ group_prefix: v }),
        },
        {
          label: 'Group IDs',
          value: s.groups.join(', '),
          placeholder: '00g1abc, 00g2def',
          hint: 'Optional fallback when Okta will not list groups. Comma separated.',
          onSave: (v) =>
            saveConfig({
              groups: v
                .split(',')
                .map((g) => g.trim())
                .filter(Boolean),
            }),
        },
        {
          label: 'Admin group',
          value: s.admin_group,
          placeholder: '00g1abc',
          hint: 'Optional. Members of this Okta group (by group ID) get the Admin role; removing them in Okta removes it. Admins added by hand are never removed.',
          allowEmpty: true,
          onSave: (v) => saveConfig({ admin_group: v }),
        },
      ]}
      test={{
        label: 'Test with my login',
        blockedReason: ready
          ? undefined
          : 'Enter the domain and client ID, and create a signing key first.',
        run: async () => {
          try {
            return describeOktaTest(
              await unwrap(api.POST('/api/admin/group-sources/okta/test', { body: {} })),
            )
          } catch (err) {
            return { ok: false, text: plain(err) }
          }
        },
      }}
    />
  )
}

const ENTRA_ID = 'card-entra-group-source-section'
const ENTRA_TITLE = 'Entra group sync'
const ENTRA_ABOUT =
  "Read each person's Microsoft Entra groups in the background, so someone removed from a group loses the access it gave within 15 minutes, whichever way they sign in."
const ENTRA_KEY = ['server-config', 'entra-group-source']

function describeEntraTest(t: EntraTest): { ok: boolean; text: string } {
  if (!t.ok)
    return { ok: false, text: t.hint || 'Entra did not accept the test. Check the settings.' }
  const n = t.groups.length
  const base = `${t.login} is in ${pluralize(n, 'group')}.`
  const skipped = t.groups.filter((g) => !g.mirrored).length
  return withAdminGroup(
    skipped ? `${base} ${skipped} would be skipped.` : base,
    t.login,
    t.admin_group,
  )
}

function EntraConnection({ api }: { api: ApiClient }) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ENTRA_KEY,
    queryFn: () => unwrap(api.GET('/api/admin/group-sources/entra')),
    retry: false,
  })
  const [msg, setMsg] = useState<Msg>(null)
  const [asking, setAsking] = useState<'off' | null>(null)
  const [busy, setBusy] = useState(false)

  if (query.isError && isPostgresOnly(query.error))
    return <CalmCard id={ENTRA_ID} title={ENTRA_TITLE} about={ENTRA_ABOUT} />
  const s: EntraStatus | undefined = query.data
  if (!s) {
    return query.isError ? (
      <p className="settings__error" role="alert">
        Couldn't load Entra group sync. Reload the page to try again.
      </p>
    ) : (
      <StateView state="loading" message="Loading Entra group sync…" />
    )
  }

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['server-config'] })
  const ready = !!s.tenant_id && !!s.client_id && s.secret_present

  const saveConfig = async (patch: {
    tenant_id?: string
    client_id?: string
    group_prefix?: string
    admin_group?: string
  }): Promise<string> => {
    const body = {
      tenant_id: s.tenant_id,
      client_id: s.client_id,
      group_prefix: s.group_prefix,
      ...patch,
    }
    if (!body.tenant_id.trim()) throw new Error('Enter the directory (tenant) ID first.')
    try {
      await unwrap(api.PUT('/api/admin/group-sources/entra/config', { body }))
    } catch (err) {
      throw new Error(plain(err), { cause: err })
    }
    await refresh()
    return 'Entra group sync settings saved.'
  }

  const run = async (action: () => Promise<string>) => {
    setBusy(true)
    setMsg(null)
    try {
      setMsg({ ok: true, text: await action() })
    } catch (err) {
      setMsg({ ok: false, text: plain(err) })
    } finally {
      setBusy(false)
      setAsking(null)
    }
  }

  const turnOn = () =>
    run(async () => {
      const r = await unwrap(
        api.PUT('/api/admin/group-sources/entra/state', { body: { enabled: true } }),
      )
      await refresh()
      if (!r.enabled) {
        throw new Error(
          r.test
            ? `Not switched on: ${describeEntraTest(r.test).text}`
            : 'Not switched on. Run the test to see why.',
        )
      }
      return 'Switched on. Groups are read from Entra every 15 minutes.'
    })

  const turnOff = () =>
    run(async () => {
      const r = await unwrap(
        api.PUT('/api/admin/group-sources/entra/state', { body: { enabled: false } }),
      )
      await refresh()
      return `Switched off. ${r.removed_memberships} group ${pluralWord(r.removed_memberships, 'membership')} that came from Entra removed.`
    })

  const copyRequest = () =>
    run(async () => {
      if (!(await copyText(s.it_request, { copied: null, failed: null })))
        throw new Error('The request could not be copied.')
      return 'Request copied. Send it to your Entra admin.'
    })

  let status: { tone: ConnectionTone; text: string }
  if (s.enabled && s.last_failure_outcome)
    status = { tone: 'bad', text: 'Last group refresh failed' }
  else if (s.enabled) status = { tone: 'ok', text: 'On' }
  else if (s.tenant_id || s.client_id || s.secret_present)
    status = ready
      ? { tone: 'off', text: 'Ready, switched off' }
      : { tone: 'warn', text: 'Setup unfinished' }
  else status = { tone: 'off', text: 'Not set up' }

  const noteLines = [
    !s.vault_ready && NO_VAULT,
    !s.tenant_id &&
      'Start by sending the request to your Entra admin, then enter the tenant and client IDs they send back.',
    !!s.tenant_id && !s.client_id && 'Next: enter the application (client) ID.',
    !!s.tenant_id && !!s.client_id && !s.secret_present && 'Next: add the client secret.',
    ready && !s.enabled && 'Next: run the test, then switch group sync on.',
    !s.enabled &&
      s.entra_memberships > 0 &&
      `${s.entra_memberships} memberships that came from Entra remain. Removing them clears them out.`,
    s.per_user_problems > 0 &&
      `${s.per_user_problems} accounts could not be matched to one Entra user.`,
    s.not_eligible_users > 0 &&
      `${s.not_eligible_users} accounts get no Entra groups because no Microsoft, Google or company sign-on has been recorded for them.`,
    s.conflicts > 0 &&
      `${s.conflicts} identity ${pluralWord(s.conflicts, 'conflict')}: an Entra user is linked to a different account. Review them with "agnes admin group-source entra bindings --conflicts".`,
  ].filter(Boolean) as string[]

  const facts: { label: string; value: ReactNode }[] = [
    { label: 'Client secret', value: s.secret_present ? 'Stored' : 'None yet' },
    { label: 'Linked accounts', value: String(s.bound_users) },
  ]
  if (s.last_failure_outcome)
    facts.push({
      label: 'Last failure',
      value: s.last_failure_at ? (
        <>
          <Timestamp value={String(s.last_failure_at)} /> ({s.last_failure_outcome})
        </>
      ) : (
        s.last_failure_outcome
      ),
    })
  else if (s.last_success_at)
    facts.push({ label: 'Last refresh', value: <Timestamp value={String(s.last_success_at)} /> })
  facts.push(...partFacts(s.sync_report, 'Entra').map(({ label, value }) => ({ label, value })))

  return (
    <TrackedConnectionCard
      id={ENTRA_ID}
      ready={ready}
      title={ENTRA_TITLE}
      about={ENTRA_ABOUT}
      status={status}
      facts={facts}
      note={
        <WriteControls>
          {noteLines.map((n) => (
            <p key={n}>{n}</p>
          ))}
          <Actions>
            <Button
              size="small"
              variant="secondary"
              disabled={busy}
              onClick={() => void copyRequest()}
            >
              Copy request for your Entra admin
            </Button>
            {s.enabled ? (
              <Button
                size="small"
                variant="secondary"
                disabled={busy}
                onClick={() => setAsking('off')}
              >
                Switch group sync off…
              </Button>
            ) : (
              <>
                <Button
                  size="small"
                  variant="secondary"
                  disabled={busy}
                  disabledReason={
                    ready ? undefined : 'Enter the tenant ID, client ID and client secret.'
                  }
                  onClick={() => void turnOn()}
                >
                  Switch group sync on
                </Button>
                {s.entra_memberships > 0 && (
                  <Button
                    size="small"
                    variant="inline"
                    disabled={busy}
                    onClick={() => setAsking('off')}
                  >
                    Remove Entra memberships…
                  </Button>
                )}
              </>
            )}
          </Actions>
          <Message msg={msg} />
          <ConfirmAction
            open={asking === 'off'}
            title="Switch group sync off?"
            body="Every group membership that came from Entra is removed, including those written when people signed in with Microsoft. The groups and the access they grant stay."
            confirmLabel="Switch off"
            busyLabel="Switching off…"
            busy={busy}
            onCancel={() => setAsking(null)}
            onConfirm={() => void turnOff()}
          />
        </WriteControls>
      }
      fields={[
        {
          label: 'Directory (tenant) ID',
          value: s.tenant_id,
          placeholder: '11111111-2222-3333-4444-555555555555',
          hint: 'From the app registration overview. Changing it switches group sync off.',
          onSave: (v) => saveConfig({ tenant_id: v }),
        },
        {
          label: 'Application (client) ID',
          value: s.client_id,
          hint: 'From the app registration overview.',
          onSave: (v) => saveConfig({ client_id: v }),
        },
        {
          label: 'Group name prefix',
          value: s.group_prefix,
          placeholder: 'agnes-',
          hint: 'Optional. Only groups whose mail (or name, for a group without mail) starts with this are copied.',
          allowEmpty: true,
          onSave: (v) => saveConfig({ group_prefix: v }),
        },
        {
          label: 'Admin group',
          value: s.admin_group,
          placeholder: '11111111-2222-3333-4444-555555555555',
          hint: 'Optional. Members of this Entra group (by group object ID, nested groups included) get the Admin role; removing them in Entra removes it. Admins added by hand are never removed.',
          allowEmpty: true,
          onSave: (v) => saveConfig({ admin_group: v }),
        },
      ]}
      keyField={
        !s.vault_ready
          ? undefined
          : {
              label: 'Client secret',
              stored: s.secret_present,
              placeholder: s.secret_present
                ? 'Paste a new secret to replace it'
                : 'Paste the client secret',
              onSave: async (value) => {
                try {
                  await unwrap(
                    api.PUT('/api/admin/group-sources/entra/client-secret', { body: { value } }),
                  )
                } catch (err) {
                  throw new Error(plain(err), { cause: err })
                }
                await refresh()
                return 'Saved. Testing it now…'
              },
              onRemove: async () => {
                try {
                  await unwrap(api.DELETE('/api/admin/group-sources/entra/client-secret'))
                } catch (err) {
                  throw new Error(plain(err), { cause: err })
                }
                await refresh()
                return 'Secret removed. Group sync is off until a new one is added.'
              },
              removeNote:
                'Group sync switches off until a new secret is added. Memberships already copied stay until you switch group sync off.',
            }
      }
      test={{
        label: 'Test with my login',
        blockedReason: ready
          ? undefined
          : 'Enter the tenant and client IDs and add the client secret first.',
        run: async () => {
          try {
            return describeEntraTest(
              await unwrap(api.POST('/api/admin/group-sources/entra/test', { body: {} })),
            )
          } catch (err) {
            return { ok: false, text: plain(err) }
          }
        },
      }}
    />
  )
}

const GOOGLE_ID = 'card-google-group-source-section'
const GOOGLE_TITLE = 'Google group sync'
const GOOGLE_ABOUT =
  "Read each person's Google Workspace groups in the background, so someone removed from a group loses the access it gave within 15 minutes. Works with a service account key or, on Google Cloud, without one."
const GOOGLE_KEY_ACCEPT = { 'application/json': ['.json'] }

function describeGoogleTest(t: GoogleTest): { ok: boolean; text: string } {
  if (!t.ok)
    return { ok: false, text: t.hint || 'Google did not accept the test. Check the settings.' }
  const n = t.groups.length
  let text = `${t.login} is in ${pluralize(n, 'group')}.`
  const skipped = t.groups.filter((g) => !g.matches_prefix).length
  if (skipped) text += ` ${skipped} would be skipped by the prefix.`
  if (t.would_deny_sign_in)
    text += ' No group matches the prefix, so this person would be refused at sign-in.'
  const admin = t.admin_group
  if (admin) {
    if (admin.error_code) text += ` The admin group ${admin.email} cannot be read: ${admin.hint}`
    else {
      const who = admin.in_groups ? `${t.login} is in it` : `${t.login} is not in it`
      text += ` Admin group ${admin.email}: ${who}${admin.in_groups && !admin.matches_prefix ? ', but its name does not match the prefix' : ''}.`
    }
  }
  return { ok: !(admin && admin.error_code), text }
}

function GoogleConnection({ api }: { api: ApiClient }) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: GOOGLE_GROUP_SOURCE_QUERY_KEY,
    queryFn: () => unwrap(api.GET('/api/admin/group-sources/google')),
    retry: false,
  })
  const [msg, setMsg] = useState<Msg>(null)
  const [asking, setAsking] = useState<'off' | null>(null)
  const [busy, setBusy] = useState(false)

  if (query.isError && query.error instanceof ApiError && query.error.status === 404) return null
  if (query.isError && isPostgresOnly(query.error))
    return <CalmCard id={GOOGLE_ID} title={GOOGLE_TITLE} about={GOOGLE_ABOUT} />
  const s: GoogleStatus | undefined = query.data
  if (!s) {
    return query.isError ? (
      <p className="settings__error" role="alert">
        Couldn't load Google group sync. Reload the page to try again.
      </p>
    ) : (
      <StateView state="loading" message="Loading Google group sync…" />
    )
  }

  const env = s.environment
  const shown = {
    subject: s.subject || (env.active ? env.subject : ''),
    sa_email: s.sa_email || (env.active ? env.sa_email : ''),
    group_prefix: s.group_prefix || (env.active ? env.group_prefix : ''),
    admin_group: s.admin_group || (env.active ? env.admin_group : ''),
  }
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['server-config'] })
  const ready = !!shown.subject

  const saveConfig = async (patch: Partial<typeof shown>): Promise<string> => {
    const body = { ...shown, ...patch }
    if (!body.subject.trim()) throw new Error('Enter the Workspace admin email first.')
    try {
      await unwrap(api.PUT('/api/admin/group-sources/google/config', { body }))
    } catch (err) {
      throw new Error(plain(err), { cause: err })
    }
    await refresh()
    return 'Google group sync settings saved.'
  }

  const run = async (action: () => Promise<string>) => {
    setBusy(true)
    setMsg(null)
    try {
      setMsg({ ok: true, text: await action() })
    } catch (err) {
      setMsg({ ok: false, text: plain(err) })
    } finally {
      setBusy(false)
      setAsking(null)
    }
  }

  const turnOn = () =>
    run(async () => {
      const r = await unwrap(
        api.PUT('/api/admin/group-sources/google/state', { body: { enabled: true } }),
      )
      await refresh()
      if (!r.enabled) {
        throw new Error(
          r.test
            ? `Not switched on: ${describeGoogleTest(r.test).text}`
            : 'Not switched on. Run the test to see why.',
        )
      }
      return 'Switched on. Groups are read from Google every 15 minutes.'
    })

  const turnOff = () =>
    run(async () => {
      const r = await unwrap(
        api.PUT('/api/admin/group-sources/google/state', { body: { enabled: false } }),
      )
      await refresh()
      return `Switched off. ${r.removed_memberships} group ${pluralWord(r.removed_memberships, 'membership')} that came from Google removed.`
    })

  const uploadKey = (file: File) =>
    run(async () => {
      const value = await file.text()
      try {
        await unwrap(
          api.PUT('/api/admin/group-sources/google/service-account-key', { body: { value } }),
        )
      } catch (err) {
        throw new Error(plain(err), { cause: err })
      }
      await refresh()
      return 'Key saved. Run the test to check it.'
    })

  const copyRequest = () =>
    run(async () => {
      if (!(await copyText(s.it_request, { copied: null, failed: null })))
        throw new Error('The request could not be copied.')
      return 'Request copied. Send it to your Google Workspace admin.'
    })

  const failedLast =
    !!s.last_failure_outcome &&
    (!s.last_success_at ||
      !s.last_failure_at ||
      new Date(String(s.last_failure_at)).getTime() > new Date(String(s.last_success_at)).getTime())
  let status: { tone: ConnectionTone; text: string }
  if (s.enabled && failedLast) status = { tone: 'bad', text: 'Last group refresh failed' }
  else if (s.enabled) status = { tone: 'ok', text: s.managed ? 'On' : 'On (environment variables)' }
  else if (shown.subject || s.key_present) status = { tone: 'off', text: 'Ready, switched off' }
  else status = { tone: 'off', text: 'Not set up' }

  const noteLines = [
    !s.vault_ready && 'No service account key can be stored: ' + NO_VAULT,
    !s.managed &&
      env.active &&
      'These settings come from environment variables on the server. Saving here changes nothing until you switch group sync on here; then these settings replace the environment variables.',
    !shown.subject &&
      'Start by sending the request to your Google Workspace admin, then enter the admin email they send back.',
    ready && !s.enabled && 'Next: run the test, then switch group sync on.',
    !s.enabled &&
      s.google_memberships > 0 &&
      `${s.google_memberships} memberships that came from Google remain. Removing them clears them out.`,
    !s.key_present &&
      s.vault_ready &&
      'No key is stored. On Google Cloud, group sync can run without one; elsewhere upload the service account key file.',
  ].filter(Boolean) as string[]

  const facts: { label: string; value: ReactNode }[] = [
    {
      label: 'Service account key',
      value: s.key_present ? (s.key_client_email ?? 'Stored') : 'None (keyless)',
    },
    { label: 'Synced people', value: String(s.synced_users) },
  ]
  if (s.last_success_at)
    facts.push({ label: 'Last refresh', value: <Timestamp value={String(s.last_success_at)} /> })
  if (s.last_failure_outcome)
    facts.push({
      label: 'Last failure',
      value: s.last_failure_at ? (
        <>
          <Timestamp value={String(s.last_failure_at)} /> ({s.last_failure_outcome})
        </>
      ) : (
        s.last_failure_outcome
      ),
    })

  facts.push(...partFacts(s.sync_report, 'Google').map(({ label, value }) => ({ label, value })))

  const offBody = `${pluralize(s.google_memberships, 'group membership')} that came from Google ${pluralWord(s.google_memberships, 'is', 'are')} removed. The groups and the access they grant stay. The group name prefix no longer limits who can sign in with Google.`

  return (
    <TrackedConnectionCard
      id={GOOGLE_ID}
      ready={ready}
      title={GOOGLE_TITLE}
      about={GOOGLE_ABOUT}
      status={status}
      facts={facts}
      note={
        <WriteControls>
          {noteLines.map((n) => (
            <p key={n}>{n}</p>
          ))}
          {s.vault_ready && (
            <FileUpload
              accept={GOOGLE_KEY_ACCEPT}
              maxFiles={1}
              multiple={false}
              disabled={busy}
              onFilesChange={(files) => {
                const file = files[0]
                if (file) void uploadKey(file)
              }}
            >
              <FileUpload.DropZone inputId="google-key-file" />
            </FileUpload>
          )}
          <Actions>
            <Button
              size="small"
              variant="secondary"
              disabled={busy}
              onClick={() => void copyRequest()}
            >
              Copy request for your Google Workspace admin
            </Button>
            {!(s.managed && s.enabled) && (
              <Button
                size="small"
                variant="secondary"
                disabled={busy}
                disabledReason={ready ? undefined : 'Enter the Workspace admin email.'}
                onClick={() => void turnOn()}
              >
                {s.enabled
                  ? 'Use these settings instead of the environment'
                  : 'Switch group sync on'}
              </Button>
            )}
            {s.enabled && (
              <Button
                size="small"
                variant="secondary"
                disabled={busy}
                onClick={() => setAsking('off')}
              >
                Switch group sync off…
              </Button>
            )}
            {!s.enabled && s.google_memberships > 0 && (
              <Button
                size="small"
                variant="inline"
                disabled={busy}
                onClick={() => setAsking('off')}
              >
                Remove Google memberships…
              </Button>
            )}
          </Actions>
          <Message msg={msg} />
          <ConfirmAction
            open={asking === 'off'}
            title="Switch group sync off?"
            body={offBody}
            confirmLabel="Switch off"
            busyLabel="Switching off…"
            busy={busy}
            onCancel={() => setAsking(null)}
            onConfirm={() => void turnOff()}
          />
        </WriteControls>
      }
      fields={[
        {
          label: 'Workspace admin email',
          value: shown.subject,
          placeholder: 'admin@example.com',
          hint: 'A Workspace admin who may read directory groups; the service account acts as this person. Changing it switches group sync off.',
          onSave: (v) => saveConfig({ subject: v }),
        },
        {
          label: 'Service account email',
          value: shown.sa_email,
          placeholder: 'agnes@project.iam.gserviceaccount.com',
          hint: 'Optional. Only used without a key, on Google Cloud.',
          allowEmpty: true,
          onSave: (v) => saveConfig({ sa_email: v }),
        },
        {
          label: 'Group name prefix',
          value: shown.group_prefix,
          placeholder: 'agnes-',
          hint: 'Optional. Only groups whose email starts with this are copied, and only people in at least one such group can sign in with Google.',
          allowEmpty: true,
          onSave: (v) => saveConfig({ group_prefix: v }),
        },
        {
          label: 'Admin group',
          value: shown.admin_group,
          placeholder: 'agnes-admins@example.com',
          hint: 'Optional. Members of this Google group (by its email) get the Admin role; removing them from it removes it. Admins added by hand are never removed.',
          allowEmpty: true,
          onSave: (v) => saveConfig({ admin_group: v }),
        },
      ]}
      keyField={
        !s.vault_ready
          ? undefined
          : {
              label: 'Service account key (JSON)',
              stored: s.key_present,
              statusText: s.key_present
                ? `Stored for ${s.key_client_email ?? 'a service account'}`
                : undefined,
              multiline: true,
              placeholder: s.key_present
                ? 'Paste a new key file to replace it'
                : 'Or paste the key file contents',
              onSave: async (value) => {
                try {
                  await unwrap(
                    api.PUT('/api/admin/group-sources/google/service-account-key', {
                      body: { value },
                    }),
                  )
                } catch (err) {
                  throw new Error(plain(err), { cause: err })
                }
                await refresh()
                return 'Saved. Testing it now…'
              },
              onRemove: async () => {
                try {
                  await unwrap(api.DELETE('/api/admin/group-sources/google/service-account-key'))
                } catch (err) {
                  throw new Error(plain(err), { cause: err })
                }
                await refresh()
                return 'Key removed. Group sync now runs without a key, which only works on Google Cloud.'
              },
              removeNote:
                'Group sync falls back to running without a key, which only works on Google Cloud. It stays switched on.',
            }
      }
      test={{
        label: 'Test with my login',
        blockedReason: ready ? undefined : 'Enter the Workspace admin email first.',
        run: async () => {
          try {
            return describeGoogleTest(
              await unwrap(api.POST('/api/admin/group-sources/google/test', { body: {} })),
            )
          } catch (err) {
            return { ok: false, text: plain(err) }
          }
        },
      }}
    />
  )
}

export const signOnModules: ConnectionModule[] = [
  {
    area: 'access',
    replaces: ['sso-section'],
    render: ({ api }) => <SsoConnection api={api} />,
  },
  {
    area: 'access',
    replaces: ['group-sources-section'],
    render: ({ api }) => <OktaConnection api={api} />,
  },
  {
    area: 'access',
    replaces: ['entra-group-source-section'],
    render: ({ api }) => <EntraConnection api={api} />,
  },
  {
    area: 'access',
    replaces: ['google-group-source-section'],
    render: ({ data, api }) =>
      valueOf(data, 'features.google_group_source') === true ? (
        <GoogleConnection api={api} />
      ) : null,
  },
]
