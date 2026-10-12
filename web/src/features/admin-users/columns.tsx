import { Avatar, Badge, Switch } from '@keboola/design'
import type { Column, OverflowMenuItem, RowAction } from '../../patterns'
import { ageInDays, formatDate, formatDateTime, formatRelative, plural } from './format'
import type { AdminUser, GroupBrief, ServiceAccount } from './types'

const STALE_PULL_DAYS = 7
const WARN = { color: 'var(--ds-accent-warn-ink)' } as const

type BadgeColor = 'amber' | 'gray-inverse' | 'green' | 'purple'

function chipColor(group: GroupBrief): BadgeColor {
  if (group.name === 'Admin') return 'amber'
  if (group.name === 'Everyone') return 'gray-inverse'
  return group.origin === 'google_sync' ? 'green' : 'purple'
}

function Person({ user }: { user: AdminUser }) {
  const named = user.name && user.name !== user.email
  return (
    <a className="tw:flex tw:items-center tw:gap-2" href={`/admin/users/${user.id}`}>
      <span aria-hidden="true">
        <Avatar user={{ name: user.name ?? undefined, email: user.email }} size={32} />
      </span>
      <span className="tw:flex tw:flex-col">
        <strong>{named ? user.name : user.email}</strong>
        {named && ' '}
        {named && <small className="tw:text-muted-foreground">{user.email}</small>}
      </span>
    </a>
  )
}

function Groups({ user }: { user: AdminUser }) {
  if (user.groups.length === 0) {
    return <span className="tw:text-muted-foreground">— no groups —</span>
  }
  return (
    <span className="tw:flex tw:flex-wrap tw:gap-1">
      {user.groups.map((group) => (
        <span key={group.id} title={group.name}>
          <Badge variant="pill" color={chipColor(group)}>
            {group.display_name || group.name}
          </Badge>
        </span>
      ))}
    </span>
  )
}

function DataAccess({ user }: { user: AdminUser }) {
  const count = user.data_package_count ?? 0
  if (count > 0) return <>{plural(count, 'package', 'packages')}</>
  if (user.is_admin) {
    return (
      <span className="tw:text-muted-foreground" title="Admins reach everything without a grant">
        — (admin)
      </span>
    )
  }
  if (user.active === false) return <span className="tw:text-muted-foreground">—</span>
  return (
    <a href="/admin/access" style={WARN}>
      No data access
    </a>
  )
}

function LastPull({ user, now }: { user: AdminUser; now: number }) {
  if (!user.last_pull_at) {
    return (
      <span
        className={(user.data_package_count ?? 0) > 0 ? undefined : 'tw:text-muted-foreground'}
        style={(user.data_package_count ?? 0) > 0 ? WARN : undefined}
      >
        Never
      </span>
    )
  }
  const age = ageInDays(user.last_pull_at, now)
  return (
    <span
      title={`Last manifest fetch ${formatDateTime(user.last_pull_at)}`}
      style={age !== null && age > STALE_PULL_DAYS ? WARN : undefined}
    >
      {formatRelative(user.last_pull_at, now)}
    </span>
  )
}

export interface UserColumnContext {
  now: number
  writing: readonly string[]
  onToggle: (user: AdminUser, active: boolean) => void
}

export function userColumns({ now, writing, onToggle }: UserColumnContext): Column<AdminUser>[] {
  return [
    { id: 'person', header: 'Person', cell: (user) => <Person user={user} /> },
    { id: 'groups', header: 'Groups', cell: (user) => <Groups user={user} /> },
    { id: 'access', header: 'Data access', cell: (user) => <DataAccess user={user} /> },
    { id: 'pull', header: 'Last pull', cell: (user) => <LastPull user={user} now={now} /> },
    {
      id: 'active',
      header: 'Active',
      cell: (user) => (
        <Switch
          size="small"
          aria-label={`Active — ${user.email}`}
          checked={user.active !== false}
          disabled={writing.includes(user.id)}
          onCheckedChange={(next) => onToggle(user, next)}
        />
      ),
    },
    {
      id: 'created',
      header: 'Created',
      cell: (user) => (
        <span title={formatDateTime(user.created_at)}>{formatDate(user.created_at)}</span>
      ),
    },
    {
      id: 'deactivated',
      header: 'Deactivated',
      cell: (user) => (
        <span title={formatDateTime(user.deactivated_at)}>{formatDate(user.deactivated_at)}</span>
      ),
    },
  ]
}

export interface UserActionHandlers {
  onResetLink: (user: AdminUser) => void
  onSetPassword: (user: AdminUser) => void
  onDelete: (user: AdminUser) => void
}

export function userRowActions(user: AdminUser, handlers: UserActionHandlers): OverflowMenuItem[] {
  const actions: OverflowMenuItem[] = [
    { label: 'Open profile', href: `/admin/users/${user.id}` },
    { label: 'Access tokens', href: `/admin/users/${user.id}#tokens` },
  ]
  if (user.is_sso_user) return actions
  return [
    ...actions,
    { label: 'Send reset link', onSelect: () => handlers.onResetLink(user) },
    { label: 'Set a password', onSelect: () => handlers.onSetPassword(user) },
    { label: 'Delete account', danger: true, onSelect: () => handlers.onDelete(user) },
  ]
}

export function userRowClass(user: AdminUser): string | undefined {
  return user.active === false ? 'is-deactivated' : undefined
}

export interface ServiceAccountColumnContext {
  writing: readonly string[]
  audiences: Record<string, string[]>
  onToggle: (account: ServiceAccount, active: boolean) => void
}

export function serviceAccountColumns({
  writing,
  audiences,
  onToggle,
}: ServiceAccountColumnContext): Column<ServiceAccount>[] {
  return [
    { id: 'name', header: 'Name', cell: (account) => account.name || account.email },
    { id: 'email', header: 'Email', cell: (account) => account.email },
    { id: 'tokens', header: 'Tokens', cell: (account) => account.token_count ?? 0 },
    { id: 'used', header: 'Last used', cell: (account) => formatDate(account.last_used_at) },
    {
      id: 'expiry',
      header: 'Soonest expiry',
      cell: (account) => formatDate(account.soonest_expiry),
    },
    {
      id: 'audience',
      header: 'Artifact audience',
      cell: (account) => {
        const names = audiences[account.id]
        return names && names.length > 0 ? names.join(', ') : '—'
      },
    },
    {
      id: 'active',
      header: 'Active',
      cell: (account) => (
        <Switch
          size="small"
          aria-label={`Active — ${account.email}`}
          checked={account.active !== false}
          disabled={writing.includes(account.id)}
          onCheckedChange={(next) => onToggle(account, next)}
        />
      ),
    },
  ]
}

export interface ServiceAccountActionHandlers {
  onMint: (account: ServiceAccount) => void
  onAudience: (account: ServiceAccount) => void
}

export function serviceAccountRowActions(
  account: ServiceAccount,
  handlers: ServiceAccountActionHandlers,
): RowAction[] {
  return [
    { label: 'Set audience', onClick: () => handlers.onAudience(account) },
    { label: 'Mint token', onClick: () => handlers.onMint(account) },
  ]
}
