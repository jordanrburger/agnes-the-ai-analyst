import type { ActionsColumn, Column, Facet } from '../../patterns'
import type { AdminAgentRow } from './types'

const OWNER_FACET: Record<AdminAgentRow['owner_state'], string> = {
  active: 'Active',
  deactivated: 'Left',
  missing: 'Account gone',
  system: 'System',
  unknown: 'Unknown',
}

export const LEAVER_FACET_KEY = 'leaver'
export const LEAVER_FACET_VALUE = 'Left behind only'

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`
}

export function isLeftBehind(row: AdminAgentRow): boolean {
  const departed = row.owner_state === 'deactivated' || row.owner_state === 'missing'
  return departed && (!row.is_default || row.live_tokens > 0)
}

export function matchesAgent(row: AdminAgentRow, term: string): boolean {
  const haystack = [row.name, row.role, row.owner_name ?? '', row.owner_email ?? '', row.slug ?? '']
    .join(' ')
    .toLowerCase()
  return haystack.includes(term.trim().toLowerCase())
}

export const AGENT_FACETS: Facet<AdminAgentRow>[] = [
  { key: 'owner', label: 'Owner', multi: true, values: (r) => [OWNER_FACET[r.owner_state]] },
  { key: 'status', label: 'State', values: (r) => [r.status === 'ready' ? 'Ready' : 'Draft'] },
  {
    key: 'shared',
    label: 'Who can use it',
    values: (r) => [r.shares.length > 0 ? 'Shared with a group' : 'Owner only'],
  },
  {
    key: 'tokens',
    label: 'Tokens',
    values: (r) => [r.live_tokens > 0 ? 'Has live tokens' : 'No live tokens'],
  },
  {
    key: 'reach',
    label: 'Reach',
    values: (r) => [r.reach.kind === 'narrowed' ? 'Narrowed' : 'Everything the owner has'],
  },
  {
    key: LEAVER_FACET_KEY,
    label: 'Left behind',
    values: (r) => (isLeftBehind(r) ? [LEAVER_FACET_VALUE] : []),
  },
]

function StatusPill({ row }: { row: AdminAgentRow }) {
  if (row.is_default) {
    if (row.name.toLowerCase() === 'default') return null
    return (
      <span
        className="adm-ag-pill"
        title="Seeded with the owner's first web chat — it is the plain chat's identity and cannot be deleted"
      >
        Default
      </span>
    )
  }
  if (row.status === 'ready') return <span className="adm-ag-pill adm-ag-pill--ready">Ready</span>
  return <span className="adm-ag-pill">Draft</span>
}

function RoleLine({ row }: { row: AdminAgentRow }) {
  if (row.role) {
    return (
      <span className="adm-ag-role" title={row.role}>
        {row.role}
      </span>
    )
  }
  if (row.is_default) return <span className="adm-ag-role">The plain chat, as this person</span>
  return <span className="adm-ag-role adm-ag-muted">No role yet</span>
}

function AgentCell({ row }: { row: AdminAgentRow }) {
  return (
    <div className="adm-ag-name">
      <span className="adm-ag-glyph" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <rect
            x={4}
            y={8}
            width={16}
            height={11}
            rx={2.5}
            stroke="currentColor"
            strokeWidth={1.6}
          />
          <path
            d="M12 4v4M8.5 13h.01M15.5 13h.01"
            stroke="currentColor"
            strokeWidth={1.6}
            strokeLinecap="round"
          />
          <circle cx={12} cy={4} r={1.2} fill="currentColor" />
        </svg>
      </span>
      <span className="adm-ag-text">
        <b>
          {row.name}
          <StatusPill row={row} />
        </b>
        <RoleLine row={row} />
      </span>
    </div>
  )
}

function OwnerCell({ row }: { row: AdminAgentRow }) {
  if (row.owner_state === 'unknown') {
    return (
      <>
        <span
          className="adm-ag-pill"
          title="The users table could not be read, so nothing can be said about this owner right now — reload to try again"
        >
          Owner unknown
        </span>{' '}
        <small>{row.owner_id}</small>
      </>
    )
  }
  if (row.owner_state === 'missing') {
    return (
      <>
        <span
          className="adm-ag-pill adm-ag-pill--gone"
          title="The owner's account no longer exists; nothing can authenticate as it"
        >
          Account gone
        </span>{' '}
        <small>{row.owner_id}</small>
      </>
    )
  }
  return (
    <>
      <a href={`/admin/users/${encodeURIComponent(row.owner_id ?? '')}`}>{row.owner_name}</a>{' '}
      {row.owner_state === 'deactivated' && (
        <span
          className="adm-ag-pill adm-ag-pill--left"
          title="Deactivated account — its agents, tokens and shares stay until an admin acts"
        >
          Left
        </span>
      )}
      {row.owner_state === 'system' && (
        <span
          className="adm-ag-pill"
          title="A built-in service account, not a person — this agent is part of the platform"
        >
          System
        </span>
      )}{' '}
      {row.owner_email && row.owner_email !== row.owner_name && <small>{row.owner_email}</small>}
    </>
  )
}

function ReachCell({ row }: { row: AdminAgentRow }) {
  if (row.reach.kind === 'all') {
    return (
      <span title="No knowledge or capability attached and every scope mode is open — the agent reaches exactly what the owner does">
        Everything the owner has
      </span>
    )
  }
  const { knowledge, plugins } = row.reach
  return (
    <>
      <span title="The owner narrowed this agent — a scope mode is pinned or something is attached; the agent reaches that subset of the owner's access">
        Narrowed
      </span>{' '}
      {knowledge || plugins ? (
        <small className="adm-ag-muted">
          {' · '}
          {plural(knowledge, 'source', 'sources')}, {plural(plugins, 'tool', 'tools')}
        </small>
      ) : (
        <small
          className="adm-ag-muted"
          title="A scope mode is pinned to a selection and nothing has been selected — on that axis the agent reaches nothing"
        >
          {' · pinned scope, nothing selected'}
        </small>
      )}
    </>
  )
}

function WhoCell({ row }: { row: AdminAgentRow }) {
  if (!row.shares_known) {
    return (
      <span className="adm-ag-muted" title="The grants table could not be read">
        Unknown
      </span>
    )
  }
  if (row.shares.length === 0) return <span className="adm-ag-muted">Owner only</span>
  const names = row.shares.map((s) => s.group ?? '')
  return (
    <>
      <a href="/admin/access" title={names.join(', ')}>
        {row.shares.length === 1 ? names[0] : `${row.shares.length} groups`}
      </a>{' '}
      {row.owner_state === 'deactivated' && (
        <small
          className="adm-ag-muted"
          title="A shared agent answers on its owner's access; with the owner deactivated every session on it is refused until the account is reactivated or the agent is deleted"
        >
          {' · paused while the owner is deactivated'}
        </small>
      )}
    </>
  )
}

function TokensCell({ row }: { row: AdminAgentRow }) {
  if (!row.tokens_known) {
    return (
      <span className="adm-ag-muted" title="The token table could not be read">
        ?
      </span>
    )
  }
  if (row.live_tokens > 0) {
    const query = row.owner_email ? `?user=${encodeURIComponent(row.owner_email)}` : ''
    return (
      <a
        href={`/admin/tokens${query}`}
        title="Live agent tokens — open the owner's tokens on the Tokens tab"
      >
        {row.live_tokens}
      </a>
    )
  }
  return <span className="adm-ag-muted">0</span>
}

export const AGENT_COLUMNS: Column<AdminAgentRow>[] = [
  {
    id: 'agent',
    header: 'Agent',
    col: { className: 'adm-ag-col--agent' },
    cell: (r) => <AgentCell row={r} />,
  },
  {
    id: 'owner',
    header: 'Owner',
    headTitle: 'The person whose access this agent runs on',
    className: 'adm-ag-owner',
    col: { className: 'adm-ag-col--owner' },
    cell: (r) => <OwnerCell row={r} />,
  },
  {
    id: 'reach',
    header: 'Reach',
    headTitle: "How much of the owner's access the agent can reach",
    col: { className: 'adm-ag-col--reach' },
    cell: (r) => <ReachCell row={r} />,
  },
  {
    id: 'who',
    header: 'Who can use it',
    headTitle: "Groups granted this agent — they use it on the owner's access",
    col: { className: 'adm-ag-col--who' },
    cell: (r) => <WhoCell row={r} />,
  },
  {
    id: 'tokens',
    header: 'Tokens',
    headTitle: 'Agent tokens still live for this agent',
    className: 'adm-ag-num',
    col: { className: 'adm-ag-col--tokens' },
    cell: (r) => <TokensCell row={r} />,
  },
]

export const AGENT_ACTIONS_COLUMN: ActionsColumn = {
  className: 'adm-ag-cell--act',
  headClassName: 'adm-ag-cell--act',
  col: { className: 'adm-ag-col--act' },
}

export interface AgentActionHandlers {
  onRevoke: (row: AdminAgentRow) => void
  onDelete: (row: AdminAgentRow) => void
  busy: (row: AdminAgentRow) => boolean
}

export function agentRowActions(row: AdminAgentRow, h: AgentActionHandlers) {
  const busy = h.busy(row)
  return (
    <div className="adm-ag-acts">
      {row.live_tokens > 0 && (
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          disabled={busy}
          title="Revoke every live token minted for this agent; the agent stays"
          onClick={() => h.onRevoke(row)}
        >
          Revoke tokens
        </button>
      )}
      {row.is_default ? (
        <span
          className="adm-ag-muted"
          title="The seeded default agent is the plain chat's identity; it lives and dies with the account"
        >
          Default · stays with the account
        </span>
      ) : row.owner_state === 'system' ? (
        <span
          className="adm-ag-muted"
          title="A platform component running as an agent — not a person's to delete"
        >
          Part of the platform
        </span>
      ) : (
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          disabled={busy}
          title="Soft-delete the agent, revoke its tokens, drop its sharing grants"
          onClick={() => h.onDelete(row)}
        >
          Delete
        </button>
      )}
    </div>
  )
}

export function agentRowClassName(row: AdminAgentRow, targetId: string): string {
  return [
    'adm-ag-row',
    row.owner_state === 'missing' && 'is-gone',
    row.id === targetId && 'is-target',
  ]
    .filter(Boolean)
    .join(' ')
}

export function headCount(total: number, owners: number): string {
  return `${plural(total, 'agent', 'agents')} · ${plural(owners, 'owner', 'owners')}`
}

export function leaverText(count: number, tokens: number) {
  return (
    <>
      <strong>{plural(count, 'agent belongs', 'agents belong')} to people who have left</strong> —
      deactivating an account does not touch its agents.{' '}
      {tokens > 0
        ? `${plural(tokens, 'agent token', 'agent tokens')} minted for them ${tokens === 1 ? 'is' : 'are'} still live. They are refused while the account is deactivated and would work again the day it is reactivated — revoke them here to close that.`
        : 'None of them holds a live token.'}
    </>
  )
}
