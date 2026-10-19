import { Badge, Button } from '@keboola/design'
import { IndexCardLink, ListRow, StatusMark, type Column } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { McpIcon } from '../mcp-sources/McpIcon'
import { authorizeHref, ConnectLink } from './ConnectionCard'
import { accessText, connectedMembers, REASONS, type ToolItem, type ToolState } from './model'
import { Popularity } from './Popularity'
import { sourceConnectHref } from './SourceCredentialCard'

export const toolHref = (key: string) => `/me/connections?tool=${encodeURIComponent(key)}`

export const TOOL_COLUMNS: Column<ToolItem>[] = [
  { id: 'name', header: 'Tool', cell: (t) => t.name },
]

export function StateLabel({
  state,
  reason,
  connected = 'Connected',
}: {
  state: ToolState
  reason: string | null
  connected?: string
}) {
  if (state === 'needs_you')
    return (
      <span className="tw:inline-flex tw:items-center tw:gap-1.5">
        <StatusMark tone="needs-you" quiet />
        <span>{reason}</span>
      </span>
    )
  if (state === 'connected')
    return (
      <Badge variant="pill" color="green-inverse">
        {connected}
      </Badge>
    )
  return (
    <Badge variant="pill" color="gray-inverse">
      {state === 'api_key' ? 'API key' : 'Not connected'}
    </Badge>
  )
}

function connectedLabel(item: ToolItem): string {
  const projects = item.kind === 'family' ? connectedMembers(item) : 0
  if (projects === 0) return 'Connected'
  return `${projects} ${projects === 1 ? 'project' : 'projects'} connected`
}

function directLink(item: ToolItem): { href: string; label: string } | null {
  if (item.kind === 'credential' && item.credential && item.state !== 'connected')
    return {
      href: sourceConnectHref(item.credential.connection),
      label: item.credential.stored ? 'Reconnect' : 'Connect',
    }
  const source = item.kind === 'source' ? item.members[0] : undefined
  if (!source || source.auth_kind !== 'oauth' || !source.can_act) return null
  if (item.state === 'not_connected') return { href: authorizeHref(source.id), label: 'Connect' }
  if (item.reason === REASONS.sign_in_again)
    return { href: authorizeHref(source.id), label: 'Reconnect' }
  return null
}

function actionLabel(item: ToolItem): string {
  if (item.state === 'api_key') return 'Set up'
  if (item.state === 'not_connected') return 'Connect'
  if (item.reason === REASONS.sign_in_again) return 'Reconnect'
  return 'Manage'
}

function ToolAction({ item, onOpen }: { item: ToolItem; onOpen: () => void }) {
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

export function toolCard(open: (key: string) => void, max: number) {
  return function ToolCard(item: ToolItem) {
    const access = accessText(item.access)
    return (
      <IndexCardLink
        href={toolHref(item.key)}
        onActivate={() => open(item.key)}
        media={<McpIcon slug={item.slug} name={item.name} hasIcon={item.hasIcon} size={48} />}
        actions={<ToolAction item={item} onOpen={() => open(item.key)} />}
        title={item.name}
        description={item.summary || undefined}
        detail={
          <span className="tw:flex tw:flex-col tw:gap-1.5">
            <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-1.5">
              <StateLabel
                state={item.state}
                reason={item.reason}
                connected={connectedLabel(item)}
              />
              {item.popular && (
                <Badge variant="pill" color="blue-inverse">
                  Popular
                </Badge>
              )}
              {item.userCount === null && (
                <Badge variant="pill" color="gray-inverse">
                  New
                </Badge>
              )}
            </span>
            <Popularity count={item.userCount} max={max} />
            {access && <span>{access}</span>}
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
      meta="Only admins see these tools. Grant one to a group to offer it."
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
