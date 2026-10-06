import { Badge, StatusDot } from '@keboola/design'
import type { Column } from '../../patterns'
import { McpIcon } from './McpIcon'
import { sourceStatus } from './status'
import type { MCPSource } from './types'

export function matchesFilter(s: MCPSource, filter: string): boolean {
  const q = filter.trim().toLowerCase()
  if (!q) return true
  return (
    (s.name ?? '').toLowerCase().includes(q) ||
    (s.transport ?? '').toLowerCase().includes(q) ||
    (s.url ?? '').toLowerCase().includes(q) ||
    (s.command ?? '').toLowerCase().includes(q)
  )
}

const MUTED = { color: 'var(--ds-text-muted)' } as const

function Endpoint({ source }: { source: MCPSource }) {
  if (source.transport === 'stdio') {
    if (!source.command) return <span style={MUTED}>—</span>
    const args = source.args && source.args.length > 0 ? ' ' + source.args.join(' ') : ''
    return <>{source.command + args}</>
  }
  return source.url ? <>{source.url}</> : <span style={MUTED}>—</span>
}

// The spans and the .row-actions wrapper are not decoration: the shared
// stylesheet (app/web/static/css/admin_mcp_sources.css) styles the cells
// through them, so a row without them renders unlike its Jinja twin.
export const MCP_SOURCE_COLUMNS: Column<MCPSource>[] = [
  {
    id: 'name',
    header: 'Name',
    cell: (s) => (
      <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <McpIcon slug={s.catalog_slug} name={s.catalog_icon_name || s.name || s.id} />
        <a className="mcp-name" href={`/admin/mcp-sources/${encodeURIComponent(s.id)}`}>
          {s.name || s.id}
        </a>
        {s.possible_duplicate ? (
          <Badge color="amber" title="Another source points at the same endpoint">
            Possible duplicate
          </Badge>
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
      <>
        <span className="tw:inline-flex tw:items-center tw:gap-1.5">
          <StatusDot status={sourceStatus(s).dot} />
          {sourceStatus(s).label}
        </span>
        {s.has_vault_secret ? (
          <span className="secret-pill" title="A vault-stored secret is set for this source">
            vault
          </span>
        ) : null}
      </>
    ),
  },
]

export function mcpSourceRowActions(
  s: MCPSource,
  onToggle: (s: MCPSource) => void,
  onDelete: (s: MCPSource) => void,
  disabled: boolean,
) {
  return (
    <div className="row-actions">
      <button
        className="icon-btn"
        data-act="toggle"
        data-id={s.id}
        disabled={disabled}
        onClick={() => onToggle(s)}
      >
        {s.enabled ? 'Disable' : 'Enable'}
      </button>
      <a className="icon-btn primary" href={`/admin/mcp-sources/${encodeURIComponent(s.id)}`}>
        Detail
      </a>
      <button
        className="icon-btn danger"
        data-act="delete"
        data-id={s.id}
        data-name={s.name || s.id}
        onClick={() => onDelete(s)}
      >
        Delete
      </button>
    </div>
  )
}
