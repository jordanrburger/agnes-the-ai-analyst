import { AppLink } from '../../patterns/AppLink'
import { Badge } from '@keboola/design'
import { StatusMark, type Column, type StatusTone } from '../../patterns'
import { McpIcon } from './McpIcon'
import { sourceLabel } from './displayName'
import {
  creatorLabel,
  lastCheckView,
  sourceStatus,
  type LastCheckView,
  type SourceStatusKind,
} from './status'
import type { MCPSource } from './types'

export function searchText(s: MCPSource): string[] {
  return [sourceLabel(s), s.name ?? '', s.transport ?? '', s.url ?? '', s.command ?? '']
}

const MUTED = { color: 'var(--ds-text-muted)' } as const

const SOURCE_TONE: Record<SourceStatusKind, StatusTone> = {
  ready: 'ready',
  'per-user': 'ready',
  'needs-auth': 'needs-you',
  'needs-setup': 'draft',
  'url-refused': 'failed',
  disabled: 'unavailable',
}

export function sourceStatusMark(source: MCPSource): { tone: StatusTone; label: string } {
  const status = sourceStatus(source)
  if (status.kind === 'per-user') return { tone: 'ready', label: 'Ready' }
  return { tone: SOURCE_TONE[status.kind], label: status.label }
}

function lastCheckTone(source: MCPSource, view: LastCheckView): StatusTone {
  if (view.dot === 'destructive') return 'failed'
  return source.last_check?.available ? 'draft' : 'unavailable'
}

function Endpoint({ source }: { source: MCPSource }) {
  if (source.transport === 'stdio') {
    if (!source.command) return <span style={MUTED}>—</span>
    const args = source.args && source.args.length > 0 ? ' ' + source.args.join(' ') : ''
    return <>{source.command + args}</>
  }
  return source.url ? <>{source.url}</> : <span style={MUTED}>—</span>
}

export const MCP_SOURCE_COLUMNS: Column<MCPSource>[] = [
  {
    id: 'name',
    header: 'Name',
    cell: (s) => (
      <span className="mcp-name-cell">
        <McpIcon slug={s.catalog_slug} name={s.catalog_icon_name || sourceLabel(s)} />
        <AppLink className="mcp-name" href={`/admin/mcp-sources/${encodeURIComponent(s.id)}`}>
          {sourceLabel(s)}
        </AppLink>
        {s.possible_duplicate ? (
          <span title="Another source points at the same endpoint">
            <StatusMark tone="needs-you" label="Possible duplicate" />
          </span>
        ) : null}
      </span>
    ),
  },
  {
    id: 'transport',
    header: 'Transport',
    className: 'mcp-col-transport',
    headClassName: 'mcp-col-transport',
    cell: (s) => (
      <span className={'transport-pill transport-' + (s.transport || 'stdio')}>
        {s.transport || 'stdio'}
      </span>
    ),
  },
  {
    id: 'endpoint',
    header: 'Endpoint',
    cell: (s) => (
      <span className="mcp-endpoint" title={s.url || s.command || ''}>
        <Endpoint source={s} />
      </span>
    ),
  },
  {
    id: 'tools',
    header: 'Tools',
    headTitle: 'Tools registered for this source (materialize + passthrough)',
    cell: (s) =>
      s.tool_count > 0 ? (
        <span className="tool-count">{s.tool_count}</span>
      ) : (
        <span style={MUTED}>0</span>
      ),
  },
  {
    id: 'status',
    header: 'Status',
    cell: (s) => (
      <span className="tw:inline-flex tw:items-center tw:gap-1.5 tw:whitespace-nowrap">
        <StatusMark {...sourceStatusMark(s)} quiet />
        {sourceStatus(s).kind === 'per-user' ? (
          <Badge variant="pill" color="gray-inverse">
            Per user
          </Badge>
        ) : null}
        {s.has_vault_secret ? (
          <span className="secret-pill" title="A vault-stored secret is set for this source">
            vault
          </span>
        ) : null}
      </span>
    ),
  },
  {
    id: 'last_check',
    header: 'Last check',
    headTitle: 'What the latest real call to this source observed, and how long ago',
    cell: (s) => {
      const view = lastCheckView(s)
      return (
        <span title={view.title}>
          {view.dot === 'success' ? (
            <span style={MUTED}>{view.text}</span>
          ) : (
            <StatusMark tone={lastCheckTone(s, view)} label={view.text} quiet />
          )}
        </span>
      )
    },
  },
  {
    id: 'created_by',
    header: 'Created by',
    cell: (s) =>
      s.created_by ? <>{creatorLabel(s)}</> : <span style={MUTED}>{creatorLabel(s)}</span>,
  },
]

export function mcpSourceRowActions(
  s: MCPSource,
  onToggle: (s: MCPSource) => void,
  onDelete: (s: MCPSource) => void,
  pending: boolean,
) {
  return (
    <div className="row-actions">
      <button
        className="icon-btn"
        data-act="toggle"
        data-id={s.id}
        disabled={pending}
        onClick={() => onToggle(s)}
      >
        {s.enabled ? 'Disable' : 'Enable'}
      </button>
      <AppLink className="icon-btn primary" href={`/admin/mcp-sources/${encodeURIComponent(s.id)}`}>
        Detail
      </AppLink>
      <button
        className="icon-btn danger"
        data-act="delete"
        data-id={s.id}
        data-name={sourceLabel(s)}
        onClick={() => onDelete(s)}
      >
        Delete
      </button>
    </div>
  )
}
