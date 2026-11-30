import { Badge, Button } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  IndexSection,
  Note,
  QUICK_FILTER_THRESHOLD,
  ResourceChip,
  ResourceName,
  StateView,
  StatusMark,
  Timestamp,
  TitleCell,
  relativeAgo,
  type Column,
  type DetailSection,
  type OverflowMenuItem,
  type StripFact,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { pluralize } from '../../patterns/pluralize'
import { accessHref, membershipSourceLabel } from '../admin-user-detail/sections'
import { jobRunMark } from '../data-app-detail/present'
import { appDetailPage } from '../data-app-detail/paths'
import { TOKEN_STATUS, computeStatus } from '../tokens/status'
import type { TokenStatus } from '../tokens/types'
import {
  DIRECTORY_IMPORT_SCOPE_PREFIX,
  READ_DATA_SCOPE,
  SHAREPOINT_SITES_SCOPE,
  type AccountAppJob,
  type AccountBoundApp,
  type AccountGroup,
  type AccountRight,
  type AccountToken,
  type ServiceAccountDetail,
} from './types'

export function accountName(account: { name?: string | null; email: string }): string {
  return account.name || account.email
}

export function boundAppHref(slug: string): string {
  return appDetailPage(slug, true)
}

export function scopeWords(scope: string): string {
  if (scope === READ_DATA_SCOPE) return 'Read data'
  if (scope.startsWith(SHAREPOINT_SITES_SCOPE)) return 'Register SharePoint sites'
  if (scope.startsWith(DIRECTORY_IMPORT_SCOPE_PREFIX))
    return `Refresh the directory source ${scope.slice(DIRECTORY_IMPORT_SCOPE_PREFIX.length)}`
  return scope
}

function tokenStatus(token: AccountToken, now: number): TokenStatus {
  return computeStatus(
    { revoked_at: token.revoked_at ?? null, expires_at: token.expires_at ?? null },
    now,
  )
}

export function activeTokens(account: ServiceAccountDetail, now: number): number {
  return (account.tokens ?? []).filter((token) => {
    const status = tokenStatus(token, now)
    return status === 'active' || status === 'expiring'
  }).length
}

function GroupChip({ id, name }: { id: string; name?: string | null }) {
  return <ResourceChip kind="group" size="sm" name={name || id} href={accessHref(id)} />
}

export const JOB_RIGHT_WORDS = {
  'write:own-groups': 'Manage its own groups',
  'read:user-lookup': 'Find users',
  'write:service-problems': 'Report service problems',
  'write:access-policies': 'Write access policies',
} as const

export function jobRightsWords(scopes: string[]): string {
  return scopes
    .map((scope) => (JOB_RIGHT_WORDS as Record<string, string>)[scope] ?? scope)
    .join(', ')
}

export function headerFacts(account: ServiceAccountDetail, now: number): StripFact[] {
  return [
    { label: 'Email', value: account.email },
    {
      label: 'Owner group',
      value: account.owner_group_id ? (
        <GroupChip id={account.owner_group_id} name={account.owner_group_name} />
      ) : (
        'No owner'
      ),
    },
    ...((account.job_scopes ?? []).length > 0
      ? [{ label: 'Job rights', value: jobRightsWords(account.job_scopes ?? []) }]
      : []),
    { label: 'Created', value: <Timestamp value={account.created_at} /> },
    {
      label: 'Last used',
      value: <Timestamp value={account.last_used_at} now={new Date(now)} empty="Never" />,
    },
  ]
}

export function AccountNotes({
  account,
  now,
  activating,
  onActivate,
}: {
  account: ServiceAccountDetail
  now: number
  activating: boolean
  onActivate: () => void
}) {
  if (account.active) return null
  return (
    <Note
      tone="warn"
      heading="This service account is deactivated"
      actions={[{ label: activating ? 'Activating…' : 'Activate', onClick: onActivate }]}
    >
      {account.deactivated_at && (
        <>
          Deactivated <Timestamp value={account.deactivated_at} now={new Date(now)} />.{' '}
        </>
      )}
      None of its tokens work. Its groups and tokens stay as they are, so activating it makes them
      work again.
      {(account.bound_apps ?? []).length > 0 &&
        ' The apps that run as it lost their access and need a redeploy after that.'}
    </Note>
  )
}

const groupColumns: Column<AccountGroup>[] = [
  {
    id: 'group',
    header: 'Group',
    cell: (group) => (
      <TitleCell
        href={accessHref(group.id)}
        title={group.name}
        badge={group.is_own_group ? <Badge color="gray-inverse">Own group</Badge> : undefined}
      />
    ),
  },
  {
    id: 'how',
    header: 'How it is in it',
    cell: (group) => (group.source ? membershipSourceLabel(group.source) : '—'),
  },
  { id: 'since', header: 'Since', cell: (group) => <Timestamp value={group.added_at} /> },
]

const grantColumns: Column<AccountRight>[] = [
  {
    id: 'grant',
    header: 'Grant',
    cell: (grant) => <Badge color="gray-inverse">{grant.resource_type_display}</Badge>,
  },
  {
    id: 'resource',
    header: 'Resource',
    cell: (grant) => (
      <ResourceName
        title={grant.display_name || grant.resource_id}
        meta={grant.display_name ? grant.resource_id : undefined}
      />
    ),
  },
  {
    id: 'through',
    header: 'Through',
    cell: (grant) => <GroupChip id={grant.group_id} name={grant.group_name} />,
  },
  { id: 'source', header: 'Source', cell: (grant) => grant.source_label || 'Granted on Access' },
]

const appColumns: Column<AccountBoundApp>[] = [
  {
    id: 'app',
    header: 'App',
    cell: (app) => (
      <TitleCell href={boundAppHref(app.slug)} title={app.name} description={app.slug} />
    ),
  },
  { id: 'state', header: 'State', cell: (app) => app.state_label },
  { id: 'jobs', header: 'Last job runs', cell: (app) => <AppJobs jobs={app.jobs ?? []} /> },
]

function reachText(token: AccountToken): string {
  if (token.scope === 'telemetry') return 'Send session telemetry only'
  const scopes = token.scopes ?? []
  if (scopes.length === 0) return 'Everything the account may'
  return scopes.map(scopeWords).join(', ')
}

function TokenState({ token, now }: { token: AccountToken; now: number }) {
  const status = TOKEN_STATUS[tokenStatus(token, now)]
  if (status.tone === 'ready') return null
  return (
    <>
      <StatusMark tone={status.tone} label={status.label} />
      {token.revoked_at && (
        <>
          {' · '}
          <Timestamp value={token.revoked_at} now={new Date(now)} />
        </>
      )}
    </>
  )
}

function tokenColumns(now: number): Column<AccountToken>[] {
  return [
    { id: 'name', header: 'Name', cell: (token) => token.name },
    { id: 'reach', header: 'Can do', cell: (token) => reachText(token) },
    {
      id: 'expires',
      header: 'Expires',
      cell: (token) => <Timestamp value={token.expires_at} now={new Date(now)} empty="Never" />,
    },
    {
      id: 'used',
      header: 'Last used',
      cell: (token) => (
        <>
          <Timestamp value={token.last_used_at} now={new Date(now)} empty="Never" />
          {token.last_used_ip ? ` · from ${token.last_used_ip}` : null}
        </>
      ),
    },
    { id: 'status', header: 'Status', cell: (token) => <TokenState token={token} now={now} /> },
  ]
}

function RelatedTable<T>({
  noun,
  rows,
  columns,
  rowKey,
  searchText,
  empty,
  rowMenu,
}: {
  noun: string
  rows: T[]
  columns: Column<T>[]
  rowKey: (row: T) => string
  searchText: (row: T) => string[]
  empty: ReactNode
  rowMenu?: { label: (row: T) => string; menu: (row: T) => OverflowMenuItem[] }
}) {
  const { term, setTerm } = useUrlSearchTerm(noun)
  return (
    <IndexSection
      headless
      title={noun}
      query={{ data: rows, isPending: false, isError: false, error: null }}
      search={
        rows.length > QUICK_FILTER_THRESHOLD
          ? { label: `Search ${noun}`, value: term, onChange: setTerm, searchText }
          : undefined
      }
      empty={empty}
      nothingFound={`No ${noun} match this search.`}
      body={{
        columns,
        rowKey,
        tableClassName: 'ds-table',
        messages: { loading: `Loading ${noun}`, empty: `No ${noun}` },
        ...(rowMenu ? { rowActions: { label: rowMenu.label, menu: rowMenu.menu } } : {}),
      }}
    />
  )
}

function countMeta(count: number, one: string, many: string): string | undefined {
  return count > 0 ? pluralize(count, one, many) : undefined
}

function AppJobs({ jobs }: { jobs: AccountAppJob[] }) {
  if (jobs.length === 0) return <span className="tw:text-sm tw:text-muted-foreground">No jobs</span>
  const now = new Date()
  return (
    <span className="tw:flex tw:flex-col tw:gap-1">
      {jobs.map((job) => (
        <span key={job.name} className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm">
          <span>{job.name}</span>
          {job.last_run_status ? (
            <>
              <StatusMark {...jobRunMark(job.last_run_status)} />
              <span className="tw:text-muted-foreground">{relativeAgo(job.last_run_at, now)}</span>
            </>
          ) : (
            <StatusMark tone="scheduled" />
          )}
        </span>
      ))}
    </span>
  )
}

export interface SectionInputs {
  account: ServiceAccountDetail
  now: number
  busy: boolean
  showApps: boolean
  onMint: () => void
  onRevoke: (token: AccountToken) => void
}

export function accountSections({
  account,
  now,
  busy,
  showApps,
  onMint,
  onRevoke,
}: SectionInputs): DetailSection[] {
  const groups = account.groups ?? []
  const grants = account.rights ?? []
  const tokens = account.tokens ?? []
  const apps = account.bound_apps ?? []
  const appsSection: DetailSection = {
    id: 'apps',
    title: 'Apps running as this account',
    meta: countMeta(apps.length, 'app', 'apps'),
    description:
      'Hosted apps an admin bound to it. They read with its grants, so deactivating or deleting it takes away their access.',
    body: (
      <RelatedTable
        noun="apps"
        rows={apps}
        columns={appColumns}
        rowKey={(app) => app.slug}
        searchText={(app) => [app.name, app.slug]}
        empty={
          <StateView
            state="empty"
            message="No app runs as this account. An admin binds one on the app's page, under Data identity."
          />
        }
      />
    ),
  }
  return [
    {
      id: 'groups',
      title: 'Groups',
      meta: countMeta(groups.length, 'group', 'groups'),
      description: 'The groups it is in. Every grant below comes through one of them.',
      body: (
        <RelatedTable
          noun="groups"
          rows={groups}
          columns={groupColumns}
          rowKey={(group) => group.id}
          searchText={(group) => [group.name]}
          empty={
            <StateView
              state="empty"
              message="It is in no group, so it reaches nothing. Add it to a group on Access."
            />
          }
        />
      ),
    },
    {
      id: 'grants',
      title: 'Grants',
      meta: countMeta(grants.length, 'grant', 'grants'),
      description:
        'Everything its groups are granted. A service account may hold only data-sharing grants.',
      body: (
        <RelatedTable
          noun="grants"
          rows={grants}
          columns={grantColumns}
          rowKey={(grant) => `${grant.group_id}:${grant.resource_type}:${grant.resource_id}`}
          searchText={(grant) => [
            grant.display_name ?? '',
            grant.resource_id,
            grant.resource_type_display,
            grant.group_name ?? '',
          ]}
          empty={
            <StateView
              state="empty"
              message="Its groups are granted nothing yet. On Access, grant its own group what the automation needs."
            />
          }
        />
      ),
    },
    {
      id: 'tokens',
      title: 'Tokens',
      meta: account.active
        ? countMeta(activeTokens(account, now), 'active token', 'active tokens')
        : countMeta(tokens.length, 'token', 'tokens'),
      description: 'What the automation signs in with. A token is shown once, when it is minted.',
      actions: (
        <Button variant="secondary" size="small" disabled={busy} onClick={onMint}>
          Mint token
        </Button>
      ),
      body: (
        <RelatedTable
          noun="tokens"
          rows={tokens}
          columns={tokenColumns(now)}
          rowKey={(token) => token.id}
          searchText={(token) => [token.name, reachText(token)]}
          empty={
            <StateView
              state="empty"
              message="No tokens yet. Mint one for the automation that runs as this account."
            />
          }
          rowMenu={{
            label: (token) => `Actions for ${token.name}`,
            menu: (token) =>
              token.revoked_at
                ? []
                : [
                    {
                      label: 'Revoke',
                      danger: true,
                      disabled: busy,
                      onSelect: () => onRevoke(token),
                    },
                  ],
          }}
        />
      ),
    },
    ...(showApps || apps.length > 0 ? [appsSection] : []),
  ]
}
