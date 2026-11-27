import { Badge, Button } from '@keboola/design'
import type { MouseEvent } from 'react'
import { ListRow, ResourceName, SignInStatus, type Column } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { McpIcon } from '../mcp-sources/McpIcon'
import { authorizeHref, ConnectLink } from './ConnectionCard'
import { accessText, connectedMembers, type ToolItem } from './model'
import { Popularity } from './Popularity'
import { sourceConnectHref } from './SourceCredentialCard'
import { pluralize } from '../../patterns/pluralize'

export const toolHref = (key: string) => `/settings/connections?tool=${encodeURIComponent(key)}`

export const TOOL_COLUMNS: Column<ToolItem>[] = [
  { id: 'name', header: 'Connection', cell: (t) => t.name },
]

function directLink(item: ToolItem): { href: string; label: string } | null {
  if (item.kind === 'credential' && item.credential && item.signIn !== 'connected')
    return {
      href: sourceConnectHref(item.credential.connection),
      label: item.signIn === 'expired' ? 'Reconnect' : 'Connect',
    }
  const source = item.kind === 'source' ? item.members[0] : undefined
  if (!source || source.auth_kind !== 'oauth' || !source.can_act) return null
  if (item.signIn === 'needed') return { href: authorizeHref(source.id), label: 'Connect' }
  if (item.signIn === 'expired') return { href: authorizeHref(source.id), label: 'Reconnect' }
  return null
}

function actionLabel(item: ToolItem): string {
  if (item.signIn === 'expired') return 'Reconnect'
  if (item.signIn === 'connected' || item.signIn === null) return 'Manage'
  return item.members[0]?.auth_kind === 'secret' && item.kind === 'source' ? 'Set up' : 'Connect'
}

const isConnected = (item: ToolItem) => item.signIn === 'connected' && !item.reason

function ToolAction({ item, onOpen }: { item: ToolItem; onOpen: () => void }) {
  if (isConnected(item)) return null
  const link = directLink(item)
  if (link)
    return (
      <ConnectLink
        href={link.href}
        label={link.label}
        name={item.name}
        variant="secondary"
        size="small"
      />
    )
  const label = actionLabel(item)
  return (
    <Button
      type="button"
      variant="secondary"
      size="small"
      aria-label={`${label} ${item.name}`}
      onClick={onOpen}
    >
      {label}
    </Button>
  )
}

function CardStatus({ item }: { item: ToolItem }) {
  const projects = item.kind === 'family' ? connectedMembers(item) : 0
  const connected = isConnected(item)
  return (
    <span className="tw:flex tw:min-w-0 tw:flex-wrap tw:items-center tw:gap-1.5">
      {item.anyExpired && <SignInStatus state="expired" />}
      {connected && <SignInStatus state="connected" />}
      {item.reason && <span>{item.reason}</span>}
      {projects > 0 && (
        <span>
          {connected
            ? pluralize(projects, 'project')
            : `${pluralize(projects, 'project')} connected`}
        </span>
      )}
      {item.popular && (
        <Badge variant="pill" color="blue-inverse">
          Popular
        </Badge>
      )}
    </span>
  )
}

export function toolCard(open: (key: string) => void, max: number) {
  return function ToolCard(item: ToolItem) {
    const access = accessText(item.access)
    return (
      <ResourceName
        variant="card"
        mark={<McpIcon slug={item.slug} name={item.name} hasIcon={item.hasIcon} size={40} />}
        title={item.name}
        subtitle={item.category}
        href={toolHref(item.key)}
        linkProps={{
          onClick: (event: MouseEvent<HTMLAnchorElement>) => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
            event.preventDefault()
            open(item.key)
          },
        }}
        titleLines={2}
        metaLines={2}
        meta={item.summary || undefined}
        pinDetail
        detail={
          <span className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
            <Popularity count={item.userCount} max={max} />
            {access && <span>{access}</span>}
            <span className="tw:flex tw:items-center tw:justify-between tw:gap-3">
              <CardStatus item={item} />
              <ToolAction item={item} onOpen={() => open(item.key)} />
            </span>
          </span>
        }
      />
    )
  }
}

export function NotOffered({ items }: { items: ToolItem[] }) {
  if (items.length === 0) return null
  return (
    <SectionCard
      id="not-offered"
      title="Not offered to anyone yet"
      collapsible="closed"
      meta="Only admins see these connections. Grant one to a group to offer it."
    >
      {items.map((item) => (
        <ListRow
          key={item.key}
          href={`/admin/mcp-sources/${encodeURIComponent(item.members[0]?.id ?? '')}`}
          title={item.name}
          sub={item.summary || undefined}
        />
      ))}
    </SectionCard>
  )
}
