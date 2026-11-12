import { Button } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { FactList, Note, Timestamp, type Fact } from '../../patterns'
import { ApiError } from '../../api/errors'
import type { MeProfileApi, Profile, RefetchResult } from './api'

const dash = (value: string | number | boolean | null | undefined) =>
  value === null || value === undefined || value === '' ? '—' : String(value)

function diffLines(result: RefetchResult): string {
  const lines = [
    ...(result.would_add ?? []).map((g) => `+ ${g}`),
    ...(result.would_remove ?? []).map((g) => `- ${g}`),
  ]
  return lines.length ? lines.join('\n') : '(no changes — cached membership matches Google)'
}

function refetchError(error: unknown): string {
  if (error instanceof ApiError) return `Failed: HTTP ${error.status}`
  return `Network error: ${error instanceof Error ? error.message : String(error)}`
}

function Refetch({ api }: { api: MeProfileApi }) {
  const refetch = useMutation({
    mutationFn: () => api.refetchGroups(),
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const result = refetch.data
  const status = refetch.isPending
    ? 'Asking Google…'
    : refetch.isError
      ? refetchError(refetch.error)
      : result
        ? 'Done — nothing was applied to the database.'
        : null
  const facts: Fact[] = result
    ? [
        {
          key: 'soft',
          label: 'soft-failed?',
          value: result.soft_failed ? "yes — Google API didn't answer" : 'no',
        },
        { key: 'prefix', label: 'prefix', value: result.prefix || '(none)' },
        {
          key: 'fetched',
          label: 'Fetched from Google (post-prefix-filter)',
          value: <pre>{(result.fetched_relevant ?? []).join('\n') || '(empty)'}</pre>,
        },
        { key: 'diff', label: 'Diff vs. cached membership', value: <pre>{diffLines(result)}</pre> },
      ]
    : []
  return (
    <div>
      <Button variant="secondary" disabled={refetch.isPending} onClick={() => refetch.mutate()}>
        Refetch from Google (dry-run)
      </Button>
      {status ? <p>{status}</p> : null}
      {result ? <FactList facts={facts} layout="columns" /> : null}
    </div>
  )
}

export function AccountDetailsBody({ profile }: { profile: Profile }) {
  const exp = profile.session_claims?.exp
  const facts: Fact[] = [
    { key: 'id', label: 'User ID', value: profile.account.id },
    { key: 'email', label: 'Email', value: profile.account.email },
  ]
  if (typeof exp === 'number')
    facts.push({
      key: 'exp',
      label: 'Session expires',
      value: <Timestamp value={new Date(exp * 1000).toISOString()} />,
    })
  return <FactList facts={facts} layout="columns" />
}

export function TroubleshootingBody({ profile, api }: { profile: Profile; api: MeProfileApi }) {
  const { account, session_claims: claims, group_sync: sync } = profile
  const userFacts: Fact[] = [
    { key: 'id', label: 'id', value: account.id },
    { key: 'email', label: 'email', value: account.email },
    { key: 'name', label: 'name', value: dash(account.name) },
    { key: 'active', label: 'active', value: account.active ? 'yes' : 'no' },
    { key: 'created', label: 'created_at', value: dash(account.created_at) },
  ]
  const claimFacts: Fact[] = claims
    ? [
        { key: 'fingerprint', label: 'fingerprint', value: `${profile.token_fingerprint ?? ''}…` },
        { key: 'sub', label: 'subject (sub)', value: dash(claims.sub) },
        { key: 'email', label: 'email', value: dash(claims.email) },
        { key: 'typ', label: 'type (typ)', value: claims.typ || 'session' },
        { key: 'iat', label: 'issued (iat)', value: dash(claims.iat) },
        { key: 'exp', label: 'expires (exp)', value: dash(claims.exp) },
        { key: 'jti', label: 'jti', value: dash(claims.jti) },
      ]
    : []
  const syncFacts: Fact[] = [
    { key: 'prefix', label: 'prefix in effect', value: profile.google_group_prefix || '(none)' },
    { key: 'count', label: 'google_sync rows', value: String(sync.google_sync_count) },
    { key: 'last', label: 'last added_at', value: dash(sync.last_added_at) },
  ]
  return (
    <div>
      <h3>User record</h3>
      <FactList facts={userFacts} layout="columns" />
      <h3>Session JWT (decoded)</h3>
      <p className="tw:text-sm tw:text-muted-foreground">
        Raw token never displayed; fingerprint correlates with logs.
      </p>
      {claims ? (
        <FactList facts={claimFacts} layout="columns" />
      ) : (
        <Note tone="neutral">No session token in the request — are you signed in via cookie?</Note>
      )}
      <h3>Last Google sync snapshot</h3>
      <p className="tw:text-sm tw:text-muted-foreground">
        Read from <code>user_group_members</code>.
      </p>
      <FactList facts={syncFacts} layout="columns" />
      {profile.debug_auth_enabled ? <Refetch api={api} /> : null}
    </div>
  )
}
