import { AppLink } from '../../patterns/AppLink'
import { Badge, Switch } from '@keboola/design'
import { PersonAvatar } from '../../patterns/PersonAvatar'
import {
  StatusMark,
  Timestamp,
  TitleCell,
  type Column,
  type OverflowMenuItem,
  type RowAction,
} from '../../patterns'
import { useMotionEnv } from '../../patterns/motion/motionEnv'
import { serviceAccountHref } from '../admin-service-account/api'
import { ageInDays } from './format'
import type { AdminUser, GroupBrief, ServiceAccount } from './types'
import { pluralize } from '../../patterns/pluralize'

const STALE_PULL_DAYS = 7

type BadgeColor = 'amber-inverse' | 'gray-inverse' | 'green-inverse' | 'purple-inverse'

function chipColor(group: GroupBrief, nextLook: boolean): BadgeColor {
  if (group.name === 'Admin') return 'amber-inverse'
  if (group.name === 'Everyone') return 'gray-inverse'
  if (group.origin === 'google_sync') return 'green-inverse'
  return nextLook ? 'gray-inverse' : 'purple-inverse'
}

function Person({ user }: { user: AdminUser }) {
  const named = user.name && user.name !== user.email
  return (
    <AppLink className="tw:flex tw:items-center tw:gap-2" href={`/admin/users/${user.id}`}>
      <span aria-hidden="true">
        <PersonAvatar user={{ name: user.name ?? undefined, email: user.email }} size={32} />
      </span>
      <span className="tw:flex tw:flex-col">
        <strong>{named ? user.name : user.email}</strong>
        {named && ' '}
        {named && <small className="tw:text-muted-foreground">{user.email}</small>}
      </span>
    </AppLink>
  )
}

function Groups({ user }: { user: AdminUser }) {
  const nextLook = useMotionEnv().look
  if (user.groups.length === 0) {
    return <span className="tw:text-muted-foreground">— no groups —</span>
  }
  return (
    <span className="tw:flex tw:flex-wrap tw:gap-1">
      {user.groups.map((group) => (
        <span key={group.id} title={group.directory_name ?? group.name}>
          <Badge variant="pill" color={chipColor(group, nextLook)}>
            {group.display_name || group.name}
          </Badge>
        </span>
      ))}
    </span>
  )
}

function DataAccess({ user }: { user: AdminUser }) {
  const count = user.data_package_count ?? 0
  if (count > 0) return <>{pluralize(count, 'package', 'packages')}</>
  if (user.is_admin) {
    return (
      <span className="tw:text-muted-foreground" title="Admins reach everything without a grant">
        — (admin)
      </span>
    )
  }
  if (user.active === false) return <span className="tw:text-muted-foreground">—</span>
  return (
    <AppLink href="/admin/access">
      <StatusMark tone="needs-you" label="No data access" />
    </AppLink>
  )
}

function LastPull({ user, now }: { user: AdminUser; now: number }) {
  if (!user.last_pull_at) {
    if (user.active !== false && (user.data_package_count ?? 0) > 0)
      return <StatusMark tone="needs-you" label="Never pulled" />
    return <span className="tw:text-muted-foreground">Never</span>
  }
  const age = ageInDays(user.last_pull_at, now)
  const stale = user.active !== false && age !== null && age > STALE_PULL_DAYS
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-1.5">
      {stale ? (
        <StatusMark tone="needs-you" compact label={`No pull in over ${STALE_PULL_DAYS} days`} />
      ) : null}
      <Timestamp value={user.last_pull_at} now={new Date(now)} />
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
      className: 'tw:whitespace-nowrap',
      cell: (user) => <Timestamp value={user.created_at} dateOnly />,
    },
    {
      id: 'deactivated',
      header: 'Deactivated',
      className: 'tw:whitespace-nowrap',
      cell: (user) => <Timestamp value={user.deactivated_at} />,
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
  linked: boolean
  onToggle: (account: ServiceAccount, active: boolean) => void
}

export function serviceAccountColumns({
  writing,
  audiences,
  linked,
  onToggle,
}: ServiceAccountColumnContext): Column<ServiceAccount>[] {
  return [
    {
      id: 'name',
      header: 'Name',
      cell: (account) =>
        linked ? (
          <TitleCell href={serviceAccountHref(account.id)} title={account.name || account.email} />
        ) : (
          account.name || account.email
        ),
    },
    { id: 'email', header: 'Email', cell: (account) => account.email },
    { id: 'tokens', header: 'Tokens', cell: (account) => account.token_count ?? 0 },
    {
      id: 'used',
      header: 'Last used',
      cell: (account) => <Timestamp value={account.last_used_at} />,
    },
    {
      id: 'expiry',
      header: 'Soonest expiry',
      cell: (account) => <Timestamp value={account.soonest_expiry} />,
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
