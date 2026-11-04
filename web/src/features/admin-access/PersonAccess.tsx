import { Avatar, Badge, Button } from '@keboola/design'
import {
  IndexBody,
  Note,
  RelatedList,
  ResourceName,
  SidePanelSection,
  type Column,
  type IndexGroup,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { AdminUser } from '../admin-users/types'
import { viaGroups } from '../admin-user-detail/sections'
import type { EffectiveAccess, EffectiveAccessItem } from '../admin-user-detail/types'
import type { AccessOverview } from './api'
import { groupHref, kindGlyph } from './model'

export function personName(user: Pick<AdminUser, 'name' | 'email'>): string {
  return user.name && user.name !== user.email ? user.name : user.email
}

export function PersonCell({ user }: { user: AdminUser }) {
  const named = user.name && user.name !== user.email
  return (
    <span className="tw:flex tw:items-center tw:gap-2">
      <span aria-hidden="true">
        <PersonAvatar user={user} />
      </span>
      <span className="tw:flex tw:min-w-0 tw:flex-col">
        <strong>{personName(user)}</strong>
        {named && <small className="tw:text-muted-foreground">{user.email}</small>}
      </span>
    </span>
  )
}

export function PersonAvatar({ user }: { user: AdminUser }) {
  return <Avatar user={{ name: user.name ?? undefined, email: user.email }} size={32} />
}

export function PersonStatus({ user }: { user: AdminUser }) {
  if (user.active === false) return <Badge color="gray-inverse">Deactivated</Badge>
  if (user.is_admin) return <Badge color="gray-inverse">Admin</Badge>
  return null
}

export function ViewAsButton({
  busy,
  blockedReason,
  onClick,
}: {
  busy: boolean
  blockedReason: string | undefined
  onClick: () => void
}) {
  return (
    <Button
      variant="secondary"
      disabled={busy || blockedReason !== undefined}
      disabledReason={blockedReason}
      onClick={onClick}
    >
      {busy ? 'Opening…' : 'View as them'}
    </Button>
  )
}

/** The groups a person is in, Everyone last: it is the one every account has. */
export function personGroups(user: AdminUser) {
  return [...user.groups].sort(
    (a, b) =>
      Number(a.name === 'Everyone') - Number(b.name === 'Everyone') ||
      (a.display_name || a.name).localeCompare(b.display_name || b.name),
  )
}

/** `inList` leaves Everyone out: every row would carry it, so it says nothing
    there. The panel keeps it, because it is where some of their access
    comes from. */
export function GroupChips({
  user,
  limit,
  inList = false,
}: {
  user: AdminUser
  limit?: number
  inList?: boolean
}) {
  const groups = personGroups(user).filter((g) => !inList || g.name !== 'Everyone')
  if (groups.length === 0) return <span className="index-cell-muted">Only what everyone has</span>
  return (
    <RelatedList
      label={`Groups ${personName(user)} is in`}
      variant="chips"
      limit={limit}
      items={groups.map((group) => ({
        href: groupHref(group.id),
        label: group.display_name || group.name,
        kind: 'group',
      }))}
    />
  )
}

const itemColumns: Column<EffectiveAccessItem>[] = [
  {
    id: 'name',
    header: 'What',
    cell: (item) => {
      // Everyone-scoped grants come back as "Everyone (workspace)"; the
      // group is called Everyone everywhere else on this page.
      const via = viaGroups(item)
        .map((g) => (g.kind === 'scope' ? 'Everyone' : g.group_name))
        .join(', ')
      return (
        <ResourceName
          kind={kindGlyph(item.resource_type)}
          title={item.name || item.resource_id}
          meta={via ? `through ${via}` : undefined}
        />
      )
    },
  },
]

function typeLabel(overview: AccessOverview | undefined, type: string): string {
  const known = overview?.resources.find((r) => r.type_key === type)?.type_display
  if (known) return known
  const words = type.replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1) + 's'
}

function byType(
  overview: AccessOverview | undefined,
  items: EffectiveAccessItem[],
): IndexGroup<EffectiveAccessItem>[] {
  const groups = new Map<string, IndexGroup<EffectiveAccessItem>>()
  const removed: EffectiveAccessItem[] = []
  for (const item of items) {
    if (item.unresolved) {
      removed.push(item)
      continue
    }
    const group = groups.get(item.resource_type) ?? {
      key: item.resource_type,
      label: typeLabel(overview, item.resource_type),
      rows: [],
    }
    group.rows.push(item)
    groups.set(item.resource_type, group)
  }
  const sorted = [...groups.values()].sort((a, b) => String(a.label).localeCompare(String(b.label)))
  // Grants on things that are gone reach nobody; they sit last, apart, so
  // they neither read as access nor pad the count.
  return removed.length
    ? [
        ...sorted,
        {
          key: 'removed',
          label: 'No longer exists',
          hint: 'Still granted, but the thing was deleted. Revoke these from the group.',
          rows: removed,
        },
      ]
    : sorted
}

export interface PersonAccessProps {
  user: AdminUser
  access: { data?: EffectiveAccess; isPending: boolean; isError: boolean }
  overview: AccessOverview | undefined
}

export function PersonAccess({ user, access, overview }: PersonAccessProps) {
  const items = access.data?.items ?? []
  const live = items.filter((item) => !item.unresolved).length
  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      {user.active === false && (
        <Note tone="neutral">
          Deactivated. They cannot sign in, so none of this reaches them until the account is
          reactivated.
        </Note>
      )}
      {access.data?.is_admin && (
        <Note tone="neutral">
          In Admin, so they can reach everything on the instance while Admin mode is on. Below is
          what their groups grant on top of that.
        </Note>
      )}
      <SidePanelSection
        title="Groups"
        description={`In ${pluralize(user.groups.length, 'group', 'groups')}. Everything below comes through one of them.`}
      >
        <GroupChips user={user} />
      </SidePanelSection>
      <SidePanelSection
        title="What they can use"
        description={
          access.data ? pluralize(live, 'thing', 'things') + ' granted to their groups.' : undefined
        }
      >
        <IndexBody<EffectiveAccessItem>
          columns={itemColumns}
          rows={items}
          rowKey={(item) => `${item.resource_type}:${item.resource_id}`}
          groups={byType(overview, items)}
          hideLoneHeader
          tableExtraClassName="data-table--stack"
          state={
            access.isPending
              ? 'loading'
              : access.isError
                ? 'failed'
                : items.length === 0
                  ? 'empty'
                  : 'ready'
          }
          messages={{
            loading: 'Loading what they can use…',
            empty: 'None of their groups grants anything yet.',
            failed: 'Could not load what they can use.',
          }}
        />
      </SidePanelSection>
    </div>
  )
}

export function ReachList({
  access,
  overview,
}: {
  access: { data?: EffectiveAccess; isPending: boolean; isError: boolean }
  overview: AccessOverview | undefined
}) {
  const items = access.data?.items ?? []
  return (
    <IndexBody<EffectiveAccessItem>
      columns={itemColumns}
      rows={items}
      rowKey={(item) => `${item.resource_type}:${item.resource_id}`}
      groups={byType(overview, items)}
      hideLoneHeader
      tableExtraClassName="data-table--stack"
      state={
        access.isPending
          ? 'loading'
          : access.isError
            ? 'failed'
            : items.length === 0
              ? 'empty'
              : 'ready'
      }
      messages={{
        loading: 'Loading what they can use…',
        empty: 'None of their groups grants anything yet.',
        failed: 'Could not load what they can use.',
      }}
    />
  )
}
