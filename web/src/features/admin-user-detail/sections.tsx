import { useState, type ReactNode } from 'react'
import { Badge, Button, Select } from '@keboola/design'
import {
  AppLink,
  FactList,
  IndexBody,
  Note,
  RowActions,
  StatusMark,
  Timestamp,
  formatUsd,
  type Column,
  type DetailSection,
  type Fact,
  type StripFact,
} from '../../patterns'
import { ApiError } from '../../api/errors'
import { StateView, type ViewState } from '../../patterns/StateView'
import type { StatusTone } from '../../patterns/statusWords'
import { useBrand } from '../../brand'

import type { AdminGroup, AdminUser } from '../admin-users/types'
import { LOG_PAGE_SIZE } from './api'
import type {
  DailyBudget,
  EffectiveAccess,
  EffectiveAccessItem,
  TableAccess,
  Membership,
  UserActivity,
  UserActivityRow,
  UserSessionRow,
  UserSessions,
  UserShareItem,
  UserShares,
  UserToken,
  ViaGroup,
} from './types'
import { pluralize } from '../../patterns/pluralize'

export interface Loaded<T> {
  data: T | undefined
  isPending: boolean
  isError: boolean
  error?: Error | null
}

export function refusedFor<T>(query: Loaded<T>, reason: string): boolean {
  return (
    query.error instanceof ApiError && query.error.status === 403 && query.error.detail === reason
  )
}

export function stateOf<T>(query: Loaded<T>, empty: boolean): ViewState | 'ready' {
  if (query.isPending) return 'loading'
  if (query.isError) return 'failed'
  return empty ? 'empty' : 'ready'
}

export function emptyMessage(title: string, body: ReactNode): ReactNode {
  return (
    <>
      <strong>{title}</strong> — {body}
    </>
  )
}

export function displayName(user: AdminUser): string {
  return user.name || user.email
}

export function headerFacts(user: AdminUser, now: number): StripFact[] {
  const facts: StripFact[] = [
    {
      label: 'Member since',
      value: user.created_at ? <Timestamp value={user.created_at} /> : 'Join date unknown',
    },
    {
      label: 'Last pulled data',
      value: user.last_pull_at ? (
        <Timestamp value={user.last_pull_at} now={new Date(now)} />
      ) : (
        'Never pulled data'
      ),
    },
  ]
  if (!user.active && user.deactivated_at)
    facts.push({
      label: 'Deactivated',
      value: <Timestamp value={user.deactivated_at} now={new Date(now)} />,
    })
  return facts
}

export function UserNotes({ user, brand }: { user: AdminUser; brand: string }) {
  return (
    <>
      {!user.active && (
        <Note tone="warn">
          <strong>This account is deactivated</strong> — they cannot sign in. Group memberships and
          access tokens are untouched, so reactivating restores everything below as it stands.
        </Note>
      )}
      {user.is_sso_user && (
        <Note tone="neutral">
          This account signs in through <strong>Google Workspace</strong> — the password and the
          account itself are managed at <code>admin.google.com</code>, so {brand} offers neither a
          password reset nor a delete. Deactivating here still blocks access to this instance.
        </Note>
      )}
    </>
  )
}

const SOURCE_LABELS: Record<string, string> = {
  admin: 'Added by an admin',
  google_sync: 'Synced from Google Workspace',
  system_seed: 'System-managed',
  instance_yaml: 'Listed in instance.yaml',
  auto: 'Auto-joined — everyone here is a member',
}

export function membershipSourceLabel(source: string): string {
  return SOURCE_LABELS[source] ?? `Added via ${source}`
}

export function accessHref(groupId?: string): string {
  return groupId ? `/admin/access?open=${encodeURIComponent(groupId)}` : '/admin/access'
}

const membershipColumns: Column<Membership>[] = [
  {
    id: 'group',
    header: 'Group',
    cell: (m) => (
      <AppLink href={accessHref(m.group_id)}>{m.group_display_name || m.group_name}</AppLink>
    ),
  },
  {
    id: 'how',
    header: 'How they got it',
    cell: (m) => (
      <>
        <em>{membershipSourceLabel(m.source)}</em>
        {m.added_at && (
          <>
            {' · '}
            <Timestamp value={m.added_at} />
          </>
        )}
      </>
    ),
  },
]

export interface GroupsProps {
  memberships: Loaded<Membership[]>
  groups: Loaded<AdminGroup[]>
  busy: boolean
  onAdd: (groupId: string) => void
  onRemove: (membership: Membership) => void
}

function AddToGroup({ memberships, groups, busy, onAdd }: GroupsProps) {
  const [picked, setPicked] = useState('')
  if (groups.isPending || memberships.isPending) return null
  if (groups.isError || memberships.isError)
    return <Note tone="warn">Could not load the groups this person can be added to.</Note>
  const memberOf = new Set((memberships.data ?? []).map((m) => m.group_id))
  const all = groups.data ?? []
  const assignable = all.filter((g) => !memberOf.has(g.id) && !g.is_google_managed)
  const skipped = all.filter((g) => !memberOf.has(g.id) && g.is_google_managed).length
  if (!assignable.length) {
    if (!all.length) return <Note tone="neutral">No groups exist on this server yet.</Note>
    if (skipped)
      return (
        <Note tone="neutral" action={{ label: 'Open Access', href: '/admin/access' }}>
          Every remaining group is managed by Google Workspace — membership flows from{' '}
          <code>admin.google.com</code>. To grant access from here, create a custom group in Access.
        </Note>
      )
    return <Note tone="neutral">This person is already in every group.</Note>
  }
  return (
    <div className="pattern-inline-form">
      <Select
        id="add-group-select"
        aria-label="Group to add"
        placeholder="— Pick a group —"
        value={picked}
        onValueChange={setPicked}
        items={assignable.map((g) => ({
          value: g.id,
          label: (g.display_name || g.name) + (g.is_system ? ' (system)' : ''),
        }))}
      />
      <Button
        variant="primary"
        size="small"
        disabled={busy}
        disabledReason={picked ? undefined : 'Pick a group.'}
        onClick={() => {
          onAdd(picked)
          setPicked('')
        }}
      >
        {busy ? 'Adding…' : 'Add to group'}
      </Button>
    </div>
  )
}

function GroupsBody(props: GroupsProps) {
  const rows = props.memberships.data
  const admin = props.groups.data?.find((g) => g.is_system && g.name === 'Admin')
  const adminLabel = admin?.display_name || 'Admin'
  return (
    <>
      {adminLabel === 'Admin' ? (
        <p>
          The groups this person belongs to. Adding them to <strong>Admin</strong> grants everything
          on the instance.
        </p>
      ) : (
        <p>
          The groups this person belongs to. Only a super admin adds them to{' '}
          <strong>{adminLabel}</strong>.
        </p>
      )}
      <IndexBody
        columns={membershipColumns}
        rows={rows}
        rowKey={(m) => m.group_id}
        state={stateOf(props.memberships, !rows?.length)}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading groups',
          empty: emptyMessage(
            'Not in any group',
            'They still get everything shared with everyone — see the effective-access read-out below. A group is what adds more on top of that. Add them to one below.',
          ),
          failed: 'Could not load group memberships.',
        }}
        rowActions={(m) =>
          m.source === 'admin' ? (
            <RowActions
              actions={[
                {
                  label: 'Remove',
                  tone: 'danger',
                  disabled: props.busy,
                  ariaLabel: `Remove from ${m.group_display_name || m.group_name}`,
                  onClick: () => props.onRemove(m),
                },
              ]}
            />
          ) : null
        }
      />
      <AddToGroup {...props} />
    </>
  )
}

function grantText(item: UserShareItem): ReactNode {
  if (!item.grants.length) return <em>nobody — not shared</em>
  return item.grants.map((grant, index) => (
    <span key={`${grant.group_id ?? grant.group ?? index}`}>
      {index > 0 && ', '}
      {grant.group ?? 'a group'} · {grant.by_owner ? 'shared by them' : `granted by ${grant.by}`}
    </span>
  ))
}

const shareColumns: Column<UserShareItem>[] = [
  {
    id: 'what',
    header: 'What',
    cell: (item) => (
      <>
        <Badge variant="pill" color="gray-inverse">
          {item.kind}
        </Badge>{' '}
        {item.href ? <AppLink href={item.href}>{item.name}</AppLink> : item.name}
      </>
    ),
  },
  { id: 'with', header: 'Shared with', cell: grantText },
  {
    id: 'manage',
    header: 'Manage',
    cell: (item) =>
      item.grants
        .filter((grant) => grant.group_id)
        .map((grant) => (
          <div key={grant.group_id}>
            <AppLink
              href={accessHref(grant.group_id as string)}
            >{`${grant.group ?? 'Group'} on Access →`}</AppLink>
          </div>
        )),
  },
]

function sharesSummary(shares: UserShares | undefined): string | undefined {
  if (!shares) return undefined
  if (!shares.owned.length) return 'nothing owned'
  const shared = shares.owned.filter((item) => item.grants.length).length
  return `${shared} of ${shares.owned.length} shared`
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

function SharesBody({ shares }: { shares: Loaded<UserShares> }) {
  const data = shares.data
  return (
    <>
      <p>
        What this person owns, and which groups can use it. Change a share on{' '}
        <AppLink href="/admin/access">Access</AppLink>.
      </p>
      <IndexBody
        columns={shareColumns}
        rows={data?.owned}
        rowKey={(item) => `${item.kind}:${item.id}`}
        state={stateOf(shares, !data?.owned.length)}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading shares',
          empty: emptyMessage(
            'Owns nothing that can be shared',
            'No agents or collections belong to this account.',
          ),
          failed: 'Could not load what this person owns.',
        }}
      />
      {data && data.kinds_covered.length > 0 && (
        <p>
          {`Covers ${data.kinds_covered.join(' and ')}.`}
          {data.kinds_missing.length > 0 &&
            ` ${capitalize(data.kinds_missing.join(', '))} are not listed yet.`}
        </p>
      )}
    </>
  )
}

export function viaGroups(item: EffectiveAccessItem): ViaGroup[] {
  return item.via_groups.flatMap((via) =>
    typeof via.group_id === 'string' && typeof via.group_name === 'string'
      ? [
          {
            group_id: via.group_id,
            group_name: via.group_name,
            kind: typeof via.kind === 'string' ? via.kind : 'group',
          },
        ]
      : [],
  )
}

const accessColumns: Column<EffectiveAccessItem>[] = [
  {
    id: 'type',
    header: 'Type',
    cell: (item) => (
      <Badge variant="pill" color="gray-inverse">
        {item.resource_type}
      </Badge>
    ),
  },
  {
    id: 'resource',
    header: 'Resource',
    cell: (item) => {
      const label = item.name || item.resource_id
      if (item.unresolved) return <em>{`${label} (no longer exists)`}</em>
      return item.href ? <AppLink href={item.href}>{label}</AppLink> : label
    },
  },
  {
    id: 'via',
    header: 'Via',
    cell: (item) =>
      viaGroups(item).map((via, index) => (
        <span key={via.group_id}>
          {index > 0 && ', '}
          <AppLink href={accessHref(via.kind === 'scope' ? undefined : via.group_id)}>
            {via.group_name}
          </AppLink>
        </span>
      )),
  },
]

type VerdictTone = 'ok' | 'no' | 'warn' | 'info'

const BLOCKED_LABELS: Record<string, string> = {
  mapping_empty: "Blocked — the filter's mapping table is empty",
  identity_unresolvable: 'Blocked — identity does not resolve',
  policy_error: 'Blocked — the row filter failed',
}

function tableVerdict(entry: TableAccess): { label: string; tone: VerdictTone; detail?: string } {
  const policy = entry.policy
  if (!entry.readable) return { label: 'Not shared', tone: 'no', detail: policy.note ?? undefined }
  const blocked = BLOCKED_LABELS[policy.reason]
  if (blocked) return { label: blocked, tone: 'warn', detail: policy.note ?? undefined }
  if (policy.reason === 'empty_slice')
    return {
      label: 'No rows',
      tone: 'no',
      detail: 'Shared with them — the row filter on it matches none of their rows.',
    }
  if (!policy.applies) return { label: 'Every row', tone: 'ok' }
  if (policy.rows_visible == null)
    return {
      label: 'Filtered — rows not counted',
      tone: 'info',
      detail: policy.note ?? undefined,
    }
  const rows = policy.rows_visible
  return { label: pluralize(rows, 'row', 'rows'), tone: rows === 0 ? 'no' : 'ok' }
}

function VerdictWord({ verdict }: { verdict: { label: string; tone: VerdictTone } }) {
  if (verdict.tone === 'warn') return <StatusMark tone="needs-you" label={verdict.label} />
  if (verdict.tone === 'no')
    return <span className="tw:text-muted-foreground">{verdict.label}</span>
  return <>{verdict.label}</>
}

const tableColumns: Column<TableAccess>[] = [
  { id: 'table', header: 'Table', cell: (entry) => <code>{entry.table_id}</code> },
  {
    id: 'sees',
    header: 'What they see',
    cell: (entry) => {
      const verdict = tableVerdict(entry)
      return (
        <>
          <VerdictWord verdict={verdict} />
          {verdict.detail ? <div>{verdict.detail}</div> : null}
        </>
      )
    },
  },
]

function EffectiveAccessBody({ access }: { access: Loaded<EffectiveAccess> }) {
  const data = access.data
  const brand = useBrand()
  return (
    <>
      <p>Every resource those groups actually carry, and which group brings each one.</p>
      {data?.is_admin && (
        <Note tone="neutral">
          This person is in <strong>Admin</strong>, so they can reach everything on the instance,
          whatever is listed below.
        </Note>
      )}
      <IndexBody
        columns={accessColumns}
        rows={data?.items}
        rowKey={(item) => `${item.resource_type}:${item.resource_id}`}
        state={stateOf(access, !data?.items.length)}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading effective access',
          empty: emptyMessage('Nothing granted', 'None of their groups carries a resource.'),
          failed: 'Could not load effective access.',
        }}
      />
      <p>
        <strong>What {brand.full} shows in each table</strong>
      </p>
      <IndexBody
        columns={tableColumns}
        rows={data?.tables}
        rowKey={(entry) => entry.table_id}
        state={stateOf(access, !data?.tables.length)}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading table access',
          empty: emptyMessage(
            'No tables registered',
            'There is nothing to read on this server yet.',
          ),
          failed: 'Could not load table access.',
        }}
      />
    </>
  )
}

export function tokenStatus(token: UserToken, now: number): { label: string; tone: StatusTone } {
  if (token.revoked_at) return { label: 'Revoked', tone: 'unavailable' }
  if (token.expires_at && new Date(token.expires_at).getTime() < now)
    return { label: 'Expired', tone: 'unavailable' }
  return { label: 'Active', tone: 'ready' }
}

export interface TokensProps {
  tokens: Loaded<UserToken[]>
  now: number
  busy: boolean
  onRevoke: (token: UserToken) => void
}

function TokensBody({ tokens, now, busy, onRevoke }: TokensProps) {
  const columns: Column<UserToken>[] = [
    {
      id: 'name',
      header: 'Name',
      cell: (t) => (
        <>
          {t.name} <code>{t.prefix}…</code>
        </>
      ),
    },
    { id: 'created', header: 'Created', cell: (t) => <Timestamp value={t.created_at} /> },
    {
      id: 'used',
      header: 'Last used',
      cell: (t) => <Timestamp value={t.last_used_at} now={new Date(now)} empty="Never" />,
    },
    {
      id: 'expires',
      header: 'Expires',
      cell: (t) => <Timestamp value={t.expires_at} empty="Never" />,
    },
    {
      id: 'status',
      header: 'Status',
      cell: (t) => {
        return <StatusMark {...tokenStatus(t, now)} quiet />
      },
    },
  ]
  return (
    <>
      <p>
        Personal access tokens issued to this account — every <code>agnes</code> CLI and API caller
        signing in as them.
      </p>
      <IndexBody
        columns={columns}
        rows={tokens.data}
        rowKey={(t) => t.id}
        state={stateOf(tokens, !tokens.data?.length)}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading access tokens',
          empty: emptyMessage(
            'No access tokens',
            'This account has never issued one, so nothing is authenticating as them outside the browser.',
          ),
          failed: 'Could not load access tokens.',
        }}
        rowActions={(t) =>
          t.revoked_at ? null : (
            <RowActions
              actions={[
                {
                  label: 'Revoke',
                  tone: 'danger',
                  disabled: busy,
                  ariaLabel: `Revoke ${t.name}`,
                  onClick: () => onRevoke(t),
                },
              ]}
            />
          )
        }
      />
    </>
  )
}

function Pager({
  offset,
  total,
  onOffset,
}: {
  offset: number
  total: number
  onOffset: (offset: number) => void
}) {
  if (total <= LOG_PAGE_SIZE) return null
  const end = Math.min(offset + LOG_PAGE_SIZE, total)
  return (
    <div className="pattern-inline-form">
      <span>{`${offset + 1}–${end} of ${total}`}</span>
      <Button
        variant="secondary"
        size="small"
        disabledReason={offset === 0 ? 'This is the first page.' : undefined}
        onClick={() => onOffset(Math.max(0, offset - LOG_PAGE_SIZE))}
      >
        Previous
      </Button>
      <Button
        variant="secondary"
        size="small"
        disabledReason={end >= total ? 'This is the last page.' : undefined}
        onClick={() => onOffset(offset + LOG_PAGE_SIZE)}
      >
        Next
      </Button>
    </div>
  )
}

function duration(seconds: number | null | undefined): string {
  if (seconds == null) return '—'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes} min`
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

export interface PagedProps<T> {
  page: Loaded<T>
  offset: number
  onOffset: (offset: number) => void
}

function sessionDownloadHref(userId: string, sessionFile: string): string {
  const slash = sessionFile.lastIndexOf('/')
  if (slash < 0) {
    return `/api/admin/users/${encodeURIComponent(userId)}/sessions/${encodeURIComponent(sessionFile)}/download`
  }
  const dir = sessionFile.slice(0, slash)
  const file = sessionFile.slice(slash + 1)
  return `/api/admin/sessions/${encodeURIComponent(dir)}/${encodeURIComponent(file)}/download`
}

function SessionsBody({
  userId,
  brand,
  page,
  offset,
  onOffset,
}: PagedProps<UserSessions> & { userId: string; brand: string }) {
  const columns: Column<UserSessionRow>[] = [
    { id: 'started', header: 'Started', cell: (s) => <Timestamp value={s.started_at} /> },
    { id: 'active', header: 'Active duration', cell: (s) => duration(s.active_seconds) },
    { id: 'tools', header: 'Tool calls', cell: (s) => s.tool_calls ?? '—' },
    { id: 'errors', header: 'Errors', cell: (s) => s.tool_errors ?? '—' },
    { id: 'model', header: 'Model', cell: (s) => s.primary_model ?? '—' },
  ]
  const data = page.data
  return (
    <>
      <p>Claude Code sessions this account has uploaded, newest first.</p>
      <IndexBody
        columns={columns}
        rows={data?.rows}
        rowKey={(s) => s.session_file}
        state={stateOf(page, !data?.rows.length)}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading sessions',
          empty: emptyMessage(
            'No sessions collected',
            <>
              Sessions arrive when this person runs Claude Code in an {brand} workspace — the{' '}
              <code>SessionEnd</code> hook uploads them.
            </>,
          ),
          failed: 'Could not load sessions.',
        }}
        rowActions={(s) => (
          <RowActions
            actions={[
              {
                label: 'Download',
                href: sessionDownloadHref(userId, s.session_file),
              },
            ]}
          />
        )}
        footer={
          data ? <Pager offset={offset} total={data.pagination.total} onOffset={onOffset} /> : null
        }
      />
    </>
  )
}

function ActivityBody({ page, offset, onOffset }: PagedProps<UserActivity>) {
  const columns: Column<UserActivityRow>[] = [
    { id: 'time', header: 'Time', cell: (a) => <Timestamp value={a.timestamp} /> },
    { id: 'action', header: 'Action', cell: (a) => <code>{a.action}</code> },
    { id: 'resource', header: 'Resource', cell: (a) => a.resource ?? '—' },
    { id: 'result', header: 'Result', cell: (a) => a.result ?? '—' },
    { id: 'client', header: 'Client', cell: (a) => a.client_kind ?? '—' },
    {
      id: 'duration',
      header: 'Duration',
      cell: (a) => (a.duration_ms == null ? '—' : `${a.duration_ms} ms`),
    },
  ]
  const data = page.data
  return (
    <>
      <p>Every server action recorded against this account, from the audit log.</p>
      <IndexBody
        columns={columns}
        rows={data?.rows}
        rowKey={(a) => String(a.id)}
        state={stateOf(page, !data?.rows.length)}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading activity',
          empty: emptyMessage(
            'No recorded activity',
            'Nothing has been logged against this account yet.',
          ),
          failed: 'Could not load activity.',
        }}
        footer={
          data ? <Pager offset={offset} total={data.pagination.total} onOffset={onOffset} /> : null
        }
      />
    </>
  )
}

export interface BudgetProps {
  budget: Loaded<DailyBudget>
  busy: boolean
  onEdit: () => void
  onRetry: () => void
}

function budgetSpent(budget: DailyBudget): string {
  return budget.spent_today_usd == null ? 'Unknown' : formatUsd(budget.spent_today_usd)
}

function limitReached(budget: DailyBudget): boolean {
  return (
    budget.effective_cap_usd > 0 &&
    budget.spent_today_usd != null &&
    budget.spent_today_usd >= budget.effective_cap_usd
  )
}

export function BudgetBody({ budget, onEdit, onRetry }: BudgetProps) {
  if (budget.isPending) return <StateView state="loading" message="Loading today's AI budget" />
  if (budget.isError || !budget.data)
    return (
      <StateView
        state="failed"
        message="Could not load today's AI budget."
        action={
          <Button variant="secondary" size="small" onClick={onRetry}>
            Try again
          </Button>
        }
      />
    )
  const data = budget.data
  if (!data.daily_cap_usd)
    return (
      <p>
        This instance sets no daily AI budget per person, so chat and agent runs have no daily
        limit. Set one under Costs in{' '}
        <AppLink href="/admin/server-config">Instance settings</AppLink>.
      </p>
    )
  const topup = data.topup
  const facts: Fact[] = [
    { label: 'Spent today', value: `${budgetSpent(data)} of ${formatUsd(data.effective_cap_usd)}` },
    {
      label: 'Daily budget',
      value: (
        <>
          {formatUsd(data.daily_cap_usd)} for everyone, set in{' '}
          <AppLink href="/admin/server-config">Instance settings</AppLink>
        </>
      ),
    },
    {
      label: 'Extra budget',
      value: topup
        ? `${formatUsd(topup.amount_usd)} from ${topup.granted_by_email ?? 'an admin'}`
        : 'None',
    },
    ...(topup?.reason ? [{ label: 'Reason', value: topup.reason }] : []),
    { label: 'Resets', value: <Timestamp value={data.resets_at} /> },
  ]
  return (
    <>
      {limitReached(data) && (
        <Note
          tone="warn"
          heading="They have used today's AI budget"
          actions={[{ label: topup ? 'Change extra budget' : 'Add extra budget', onClick: onEdit }]}
        >
          Their messages and the agent runs they start are refused until midnight UTC.
        </Note>
      )}
      <FactList facts={facts} />
    </>
  )
}

export function budgetActions({ budget, busy, onEdit }: BudgetProps): ReactNode {
  const data = budget.data
  if (!data?.daily_cap_usd || limitReached(data)) return undefined
  return (
    <Button variant="secondary" size="small" disabled={busy} onClick={onEdit}>
      {data.topup ? 'Change extra budget' : 'Add extra budget'}
    </Button>
  )
}

export interface SectionInputs {
  user: AdminUser
  brand: string
  groups: GroupsProps
  shares: Loaded<UserShares>
  access: Loaded<EffectiveAccess>
  tokens: TokensProps
  budget: BudgetProps
  sessions: PagedProps<UserSessions>
  activity: PagedProps<UserActivity>
}

export function userSections(inputs: SectionInputs): DetailSection[] {
  const { user, brand } = inputs
  const memberships = inputs.groups.memberships.data
  const tokenCount = inputs.tokens.tokens.data?.filter(
    (t) => tokenStatus(t, inputs.tokens.now).label === 'Active',
  ).length
  const hasSessions = (inputs.sessions.page.data?.pagination.total ?? 0) > 0
  const hidden = new Set<string>()
  if (refusedFor(inputs.sessions.page, 'transcript_access_required')) hidden.add('sessions')
  if (refusedFor(inputs.activity.page, 'audit_log_access_required')) hidden.add('activity')
  const sections: DetailSection[] = [
    {
      id: 'groups',
      title: 'Groups',
      meta: memberships ? pluralize(memberships.length, 'group', 'groups') : undefined,
      body: <GroupsBody {...inputs.groups} />,
    },
    {
      id: 'shares',
      title: 'Shares',
      meta: sharesSummary(inputs.shares.data),
      collapsible: 'closed',
      body: <SharesBody shares={inputs.shares} />,
    },
    {
      id: 'effective-access',
      title: 'Effective access',
      collapsible: 'closed',
      body: <EffectiveAccessBody access={inputs.access} />,
    },
    {
      id: 'tokens',
      title: 'Access tokens',
      meta: tokenCount == null ? undefined : pluralize(tokenCount, 'active token', 'active tokens'),
      body: <TokensBody {...inputs.tokens} />,
    },
    {
      id: 'ai-budget',
      title: 'AI budget today',
      meta: inputs.budget.budget.data?.daily_cap_usd
        ? `${budgetSpent(inputs.budget.budget.data)} of ${formatUsd(inputs.budget.budget.data.effective_cap_usd)} spent`
        : undefined,
      actions: budgetActions(inputs.budget),
      body: <BudgetBody {...inputs.budget} />,
    },
    {
      id: 'sessions',
      title: 'Sessions',
      collapsible: 'closed',
      actions: hasSessions ? (
        <Button variant="secondary" size="small" asChild>
          <AppLink href={`/api/admin/users/${encodeURIComponent(user.id)}/sessions/download-all`}>
            Download all (.zip)
          </AppLink>
        </Button>
      ) : undefined,
      body: <SessionsBody userId={user.id} brand={brand} {...inputs.sessions} />,
    },
    {
      id: 'activity',
      title: 'Activity',
      collapsible: 'closed',
      body: <ActivityBody {...inputs.activity} />,
    },
    relatedViewsSection(user.id, brand),
  ]
  return sections.filter((section) => !hidden.has(section.id))
}

export function relatedViewsSection(userId: string, brand: string): DetailSection {
  return {
    id: 'related-views',
    title: '',
    frame: false,
    body: (
      <p className="tw:text-sm tw:text-muted-foreground">
        Groups and their grants live in <AppLink href="/admin/access">Access</AppLink> · every token
        on the instance in <AppLink href="/admin/tokens">Tokens</AppLink> · what this person
        actually does with {brand} in{' '}
        <AppLink href={`/admin/adoption/users/${encodeURIComponent(userId)}`}>Adoption</AppLink>.
      </p>
    ),
  }
}
