import { Badge, ButtonInline } from '@keboola/design'
import { RowActions, type Column, type Facet, type RowAction } from '../../patterns'
import type { AdminAgentRow } from './types'

const OWNER_FACET: Record<AdminAgentRow['owner_state'], string> = {
  active: 'Active',
  deactivated: 'Deactivated',
  missing: 'Account gone',
  system: 'System',
  unknown: 'Unknown',
}

export const LEAVER_FACET_KEY = 'leaver'
export const LEAVER_FACET_VALUE = 'Left behind only'
export const WAITING_FACET_KEY = 'waiting'
export const WAITING_FACET_VALUE = 'Only these'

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
    values: (r) => [
      !r.shares_known ? 'Unknown' : r.shares.length > 0 ? 'Shared with a group' : 'Owner only',
    ],
  },
  {
    key: 'tokens',
    label: 'Tokens',
    values: (r) => [
      !r.tokens_known ? 'Unknown' : r.live_tokens > 0 ? 'Has live tokens' : 'No live tokens',
    ],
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
  {
    key: WAITING_FACET_KEY,
    label: 'Waiting for approval',
    values: (r) => (r.pending_shares.length > 0 ? [WAITING_FACET_VALUE] : []),
  },
]

function StatusPill({ row }: { row: AdminAgentRow }) {
  if (row.is_default) {
    if (row.name.toLowerCase() === 'default') return null
    return (
      <Badge
        variant="pill"
        color="gray-inverse"
        title="Seeded with the owner's first web chat — it is the plain chat's identity and cannot be deleted"
      >
        Default
      </Badge>
    )
  }
  if (row.status === 'ready')
    return (
      <Badge variant="pill" color="green-inverse">
        Ready
      </Badge>
    )
  return (
    <Badge variant="pill" color="gray-inverse">
      Draft
    </Badge>
  )
}

function RoleLine({ row }: { row: AdminAgentRow }) {
  if (row.role)
    return (
      <div>
        <small title={row.role}>{row.role}</small>
      </div>
    )
  if (row.is_default)
    return (
      <div>
        <small>The plain chat, as this person</small>
      </div>
    )
  return (
    <div>
      <small>No role yet</small>
    </div>
  )
}

function AgentCell({ row, onOpen }: { row: AdminAgentRow; onOpen: (row: AdminAgentRow) => void }) {
  return (
    <>
      <div>
        <ButtonInline
          type="button"
          className="tw:font-semibold"
          aria-label={`Open “${row.name}”`}
          onClick={() => onOpen(row)}
        >
          {row.name}
        </ButtonInline>{' '}
        <StatusPill row={row} />
      </div>
      <RoleLine row={row} />
    </>
  )
}

function OwnerCell({ row }: { row: AdminAgentRow }) {
  if (row.owner_state === 'unknown') {
    return (
      <>
        <Badge
          variant="pill"
          color="gray-inverse"
          title="The users table could not be read, so nothing can be said about this owner right now — reload to try again"
        >
          Owner unknown
        </Badge>
        <div>
          <small>{row.owner_id}</small>
        </div>
      </>
    )
  }
  if (row.owner_state === 'missing') {
    return (
      <>
        <Badge
          variant="pill"
          color="red"
          className="tw:bg-error-100 tw:text-error-700"
          title="The owner's account no longer exists; nothing can authenticate as it"
        >
          Account gone
        </Badge>
        <div>
          <small>{row.owner_id}</small>
        </div>
      </>
    )
  }
  return (
    <>
      <a href={`/admin/users/${encodeURIComponent(row.owner_id ?? '')}`}>{row.owner_name}</a>{' '}
      {row.owner_state === 'deactivated' && (
        <Badge
          variant="pill"
          color="orange-inverse"
          title="Deactivated account — its agents, tokens and shares stay until an admin acts"
        >
          Deactivated
        </Badge>
      )}
      {row.owner_state === 'system' && (
        <Badge
          variant="pill"
          color="gray-inverse"
          title="A built-in service account, not a person — this agent is part of the platform"
        >
          System
        </Badge>
      )}
      {row.owner_email && row.owner_email !== row.owner_name && (
        <div>
          <small>{row.owner_email}</small>
        </div>
      )}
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
  const open = [
    row.reach.tables_mode,
    row.reach.plugins_mode,
    row.reach.connections_mode,
    row.reach.memory_mode,
  ].filter((m) => m === 'all').length
  return (
    <>
      <span title="The owner narrowed this agent — a scope mode is pinned or something is attached; the agent reaches that subset of the owner's access">
        Narrowed
      </span>{' '}
      {knowledge || plugins ? (
        <small>
          {' · '}
          {plural(knowledge, 'source', 'sources')},{' '}
          {plural(plugins, 'skill or connection', 'skills and connections')}
        </small>
      ) : open > 0 ? (
        <small title="Some areas use everything the owner can reach; nothing is attached in the others">
          {' · open areas, nothing attached'}
        </small>
      ) : (
        <small title="A scope mode is pinned to a selection and nothing has been selected — on that axis the agent reaches nothing">
          {' · pinned scope, nothing selected'}
        </small>
      )}
    </>
  )
}

/** A compact marker that requests wait for this agent — they are decided on
    the Requests tab, not here. Links to the first one. */
function SharePendingChip({ row }: { row: AdminAgentRow }) {
  const [first] = row.pending_shares
  if (!first) return null
  const n = row.pending_shares.length
  return (
    <div className="tw:mt-1">
      <a
        href={`/admin/agents/requests#request-${first.request_id}`}
        title={`${n} ${n === 1 ? 'request' : 'requests'} to share this agent ${n === 1 ? 'is' : 'are'} waiting on the Requests tab`}
      >
        <Badge variant="pill" color="orange-inverse">
          Share pending
        </Badge>
      </a>
    </div>
  )
}

function WhoCell({ row }: { row: AdminAgentRow }) {
  const blocks = <SharePendingChip row={row} />
  if (!row.shares_known) {
    return (
      <>
        <small title="The grants table could not be read">Unknown</small>
        {blocks}
      </>
    )
  }
  if (row.shares.length === 0)
    return (
      <>
        <small>Owner only</small>
        {blocks}
      </>
    )
  const names = row.shares.map((s) => s.group ?? '')
  return (
    <>
      <a href="/admin/access" title={names.join(', ')}>
        {row.shares.length === 1 ? names[0] : `${row.shares.length} groups`}
      </a>{' '}
      {row.owner_state === 'deactivated' && (
        <small title="A shared agent answers on its owner's access; with the owner deactivated every session on it is refused until the account is reactivated or the agent is deleted">
          {' · paused while the owner is deactivated'}
        </small>
      )}
      {blocks}
    </>
  )
}

function TokensCell({ row }: { row: AdminAgentRow }) {
  if (!row.tokens_known) {
    return <small title="The token table could not be read">?</small>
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
  return <small>0</small>
}

export interface AgentColumnHandlers {
  onOpen: (row: AdminAgentRow) => void
}

export function agentColumns(h: AgentColumnHandlers): Column<AdminAgentRow>[] {
  return [
    {
      id: 'agent',
      header: 'Agent',
      cell: (r) => <AgentCell row={r} onOpen={h.onOpen} />,
    },
    {
      id: 'owner',
      header: 'Owner',
      headTitle: 'The person whose access this agent runs on',
      cell: (r) => <OwnerCell row={r} />,
    },
    {
      id: 'reach',
      header: 'Reach',
      headTitle: "How much of the owner's access the agent can reach",
      cell: (r) => <ReachCell row={r} />,
    },
    {
      id: 'who',
      header: 'Who can use it',
      headTitle: "Groups granted this agent — they use it on the owner's access",
      cell: (r) => <WhoCell row={r} />,
    },
    {
      id: 'tokens',
      header: 'Tokens',
      headTitle: 'Agent tokens still live for this agent',
      cell: (r) => <TokensCell row={r} />,
    },
  ]
}

export interface AgentActionHandlers {
  onRevoke: (row: AdminAgentRow) => void
  onDelete: (row: AdminAgentRow) => void
  busy: (row: AdminAgentRow) => boolean
}

export function agentRowActions(row: AdminAgentRow, h: AgentActionHandlers) {
  const busy = h.busy(row)
  const actions: RowAction[] = []
  if (row.live_tokens > 0) {
    actions.push({
      label: 'Revoke tokens',
      disabled: busy,
      title: 'Revoke every live token minted for this agent; the agent stays',
      onClick: () => h.onRevoke(row),
    })
  }
  if (!row.is_default && row.owner_state !== 'system') {
    actions.push({
      label: 'Delete',
      disabled: busy,
      title: 'Soft-delete the agent, revoke its tokens, drop its sharing grants',
      onClick: () => h.onDelete(row),
    })
  }
  return (
    <>
      <RowActions actions={actions} />
      {row.is_default && (
        <small title="The seeded default agent is the plain chat's identity; it lives and dies with the account">
          Default · stays with the account
        </small>
      )}
      {!row.is_default && row.owner_state === 'system' && (
        <small title="A platform component running as an agent — not a person's to delete">
          Part of the platform
        </small>
      )}
    </>
  )
}

export function agentRowClassName(row: AdminAgentRow, targetId: string): string | undefined {
  return row.id === targetId ? 'is-target' : undefined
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

export const PENDING_UNREADABLE_TEXT =
  "Share requests couldn't be loaded, so waiting requests aren't shown. Reload to try again."
