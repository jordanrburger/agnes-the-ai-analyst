import { AppLink } from '../../patterns/AppLink'
import { Badge, ButtonInline } from '@keboola/design'
import {
  OverflowMenu,
  RowActions,
  StatusMark,
  type ActionsColumn,
  type Column,
  type Facet,
  type OverflowMenuItem,
  type RowAction,
} from '../../patterns'
import {
  SHARING_FIELD,
  SHARING_LABEL,
  SHARING_PENDING,
  type SharingLevel,
} from '../../patterns/sharing'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { glassEnabled } from '../../patterns/glass/glassLooks'
import { adminAvatarState } from './avatarState'
import { NEEDS_OWNER_WORD, STATUS_WORDS, type StatusTone } from '../../patterns/statusWords'
import { statusFromFacts, statusWordsFor } from '../agents-list/model'
import type { AdminAgentRow } from './types'
import { pluralWord, pluralize } from '../../patterns/pluralize'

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

const SHARING_UNKNOWN = 'Unknown'

export function agentSharingLevel(row: AdminAgentRow): SharingLevel | null {
  if (!row.shares_known) return null
  if (row.shares.some((s) => s.is_everyone)) return 'everyone'
  return row.shares.length > 0 ? 'groups' : 'private'
}

export function isLeftBehind(row: AdminAgentRow): boolean {
  const departed = row.owner_state === 'deactivated' || row.owner_state === 'missing'
  return departed && (!row.is_default || row.live_tokens > 0)
}

export function agentName(row: AdminAgentRow, brand: string): string {
  return row.is_default ? brand : row.name
}

const isUnpublished = (row: AdminAgentRow) => !row.is_default && row.status !== 'ready'

export function adminAgentStatus(row: AdminAgentRow): { tone: StatusTone; label: string } | null {
  if (!row.run_health_known)
    return isUnpublished(row) ? { tone: 'draft', label: STATUS_WORDS.draft } : null
  const status = statusFromFacts({
    asking: row.asking,
    failed: row.failed,
    stuck: row.stuck,
    running: row.running,
    unavailable: row.owner_state === 'deactivated' || row.owner_state === 'missing',
    published: !isUnpublished(row),
  })
  if (status.tone === 'needs-you') return { tone: status.tone, label: NEEDS_OWNER_WORD }
  return { tone: status.tone, label: statusWordsFor(status, row.asking) }
}

function adminRunStatus(row: AdminAgentRow): { tone: StatusTone; label: string } | null {
  const status = adminAgentStatus(row)
  return status && status.tone !== 'draft' ? status : null
}

export function agentSearchText(row: AdminAgentRow, brand = ''): string[] {
  return [
    row.is_default ? brand : '',
    row.name,
    row.role,
    row.owner_name ?? '',
    row.owner_email ?? '',
    row.slug ?? '',
  ]
}

const STATE_OPTIONS = [
  NEEDS_OWNER_WORD,
  STATUS_WORDS.failed,
  STATUS_WORDS.stuck,
  STATUS_WORDS.running,
  STATUS_WORDS.unavailable,
  STATUS_WORDS.ready,
  STATUS_WORDS.draft,
]

export const AGENT_FACETS: Facet<AdminAgentRow>[] = [
  { key: 'owner', label: 'Owner', multi: true, values: (r) => [OWNER_FACET[r.owner_state]] },
  {
    key: 'status',
    label: 'State',
    options: STATE_OPTIONS,
    order: STATE_OPTIONS,
    values: (r) => [adminAgentStatus(r)?.label ?? 'Unknown'],
  },
  {
    key: 'shared',
    label: SHARING_FIELD,
    order: [SHARING_LABEL.private, SHARING_LABEL.groups, SHARING_LABEL.everyone, SHARING_UNKNOWN],
    values: (r) => {
      const level = agentSharingLevel(r)
      return [level ? SHARING_LABEL[level] : SHARING_UNKNOWN]
    },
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
    values: (r) => [reachFacet(r)],
  },
  {
    key: LEAVER_FACET_KEY,
    label: 'Left behind',
    values: (r) => (isLeftBehind(r) ? [LEAVER_FACET_VALUE] : []),
  },
  {
    key: WAITING_FACET_KEY,
    label: SHARING_PENDING,
    values: (r) => (r.pending_shares.length > 0 ? [WAITING_FACET_VALUE] : []),
  },
]

function RoleLine({ row }: { row: AdminAgentRow }) {
  const role = row.role || (row.is_default ? 'Built in · every chat starts here' : 'No role yet')
  const text = !isUnpublished(row)
    ? role
    : row.role
      ? `${STATUS_WORDS.draft} · ${role}`
      : STATUS_WORDS.draft
  return (
    <div>
      <small title={row.role || undefined}>{text}</small>
    </div>
  )
}

function AgentCell({
  row,
  brand,
  onOpen,
}: {
  row: AdminAgentRow
  brand: string
  onOpen: (row: AdminAgentRow) => void
}) {
  const name = agentName(row, brand)
  const status = adminRunStatus(row)
  return (
    <div className="tw:flex tw:items-center tw:gap-3">
      <AgentAvatar
        seed={row.id}
        kind={
          row.is_default
            ? 'default'
            : glassEnabled() && row.owner_state === 'deactivated'
              ? 'gone'
              : 'named'
        }
        size={28}
        state={glassEnabled() ? adminAvatarState(row) : undefined}
        look={row.avatar}
      />
      <div className="tw:min-w-0">
        <div>
          <ButtonInline
            type="button"
            variant="link-reverse"
            color="dark"
            className="tw:text-left tw:font-semibold"
            aria-label={`Open “${name}”`}
            onClick={() => onOpen(row)}
          >
            {name}
          </ButtonInline>{' '}
          {status && <StatusMark tone={status.tone} label={status.label} quiet />}
        </div>
        <RoleLine row={row} />
      </div>
    </div>
  )
}

function OwnerCell({ row }: { row: AdminAgentRow }) {
  if (row.owner_state === 'unknown') {
    return (
      <>
        <span title="The users table could not be read, so nothing can be said about this owner right now — reload to try again">
          <StatusMark tone="unavailable" label="Owner unknown" />
        </span>
        <div>
          <small>{row.owner_id}</small>
        </div>
      </>
    )
  }
  if (row.owner_state === 'missing') {
    return (
      <>
        <span title="The owner's account no longer exists; nothing can authenticate as it">
          <StatusMark tone="failed" label="Account gone" />
        </span>
        <div>
          <small>{row.owner_id}</small>
        </div>
      </>
    )
  }
  return (
    <>
      <AppLink href={`/admin/users/${encodeURIComponent(row.owner_id ?? '')}`}>
        {row.owner_name}
      </AppLink>{' '}
      {row.owner_state === 'deactivated' && (
        <span title="Deactivated account — its agents, tokens and shares stay until an admin acts">
          <StatusMark tone="stopped" label="Deactivated" />
        </span>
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

function reachOwner(row: AdminAgentRow): string {
  const name = row.owner_name ?? ''
  if (!name) return 'the owner'
  return row.owner_state === 'system' ? name : (name.split(' ')[0] ?? name)
}

const OPEN_AREA_WORDS: [keyof AdminAgentRow['reach'], string][] = [
  ['tables_mode', 'data'],
  ['plugins_mode', 'skills'],
  ['connections_mode', 'connections'],
  ['memory_mode', 'memory'],
]

function listWords(parts: string[]): string {
  if (parts.length <= 1) return parts.join('')
  return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
}

function attachedParts(reach: AdminAgentRow['reach']): string[] {
  const data = (reach.packages ?? 0) + (reach.collections ?? 0)
  const typed = [
    data ? pluralize(data, 'data source', 'data sources') : '',
    reach.memory_domains ? pluralize(reach.memory_domains, 'memory domain', 'memory domains') : '',
    reach.skills ? pluralize(reach.skills, 'skill', 'skills') : '',
    reach.connections ? pluralize(reach.connections, 'connection', 'connections') : '',
  ].filter(Boolean)
  if (typed.length) return typed
  const total = reach.knowledge + reach.plugins
  return total ? [pluralize(total, 'item', 'items')] : []
}

type ReachBranch = 'all' | 'attached' | 'areas' | 'none'

function reachShape(row: AdminAgentRow): {
  branch: ReachBranch
  open: string[]
  attached: string[]
} {
  const open = OPEN_AREA_WORDS.filter(([mode]) => row.reach[mode] === 'all').map(([, w]) => w)
  const attached = attachedParts(row.reach)
  if (row.reach.kind === 'all') return { branch: 'all', open, attached }
  if (attached.length) return { branch: 'attached', open, attached }
  return { branch: open.length ? 'areas' : 'none', open, attached }
}

export function reachWords(row: AdminAgentRow): { text: string; extra: string | null } {
  const owner = reachOwner(row)
  const { branch, open, attached } = reachShape(row)
  const areas = open.length ? `${owner} can reach in ${listWords(open)}` : ''
  if (branch === 'all') return { text: `Everything ${owner} can reach`, extra: null }
  if (branch === 'attached') {
    return {
      text: `Only what ${owner} attached: ${attached.join(', ')}`,
      extra: areas ? `Plus everything ${areas}` : null,
    }
  }
  if (branch === 'areas') return { text: `Everything ${areas}, nothing else`, extra: null }
  return { text: 'Nothing attached yet', extra: null }
}

const REACH_FACET: Record<ReachBranch, string> = {
  all: 'Everything the owner can reach',
  attached: 'Only what was attached',
  areas: 'Everything in some areas',
  none: 'Nothing attached yet',
}

function reachFacet(row: AdminAgentRow): string {
  return REACH_FACET[reachShape(row).branch]
}

function ReachCell({ row }: { row: AdminAgentRow }) {
  const { text, extra } = reachWords(row)
  return (
    <>
      <span>{text}</span>
      {extra && (
        <div>
          <small>{extra}</small>
        </div>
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
      <AppLink
        href={`/admin/agents/requests#request-${first.request_id}`}
        title={`${pluralize(n, 'request')} to share this agent with ${row.pending_shares.map((p) => p.group).join(', ')} ${pluralWord(n, 'is', 'are')} waiting on the Requests tab`}
      >
        <StatusMark tone="needs-you" label={SHARING_PENDING} />
      </AppLink>
    </div>
  )
}

function WhoCell({ row }: { row: AdminAgentRow }) {
  const blocks = <SharePendingChip row={row} />
  const level = agentSharingLevel(row)
  if (!level) {
    return (
      <>
        <small title="The grants table could not be read">{SHARING_UNKNOWN}</small>
        {blocks}
      </>
    )
  }
  if (level === 'private')
    return (
      <>
        <small>{SHARING_LABEL.private}</small>
        {blocks}
      </>
    )
  const names = row.shares.map((s) => s.group ?? '')
  return (
    <>
      <AppLink href="/admin/access" title={names.join(', ')}>
        {level === 'everyone'
          ? SHARING_LABEL.everyone
          : row.shares.length === 1
            ? names[0]
            : `${row.shares.length} groups`}
      </AppLink>{' '}
      {row.owner_state === 'deactivated' && (
        <small title="A shared agent depends on its owner's account; with the owner deactivated every session on it is refused until the account is reactivated or the agent is deleted">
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
      <AppLink
        href={`/admin/tokens${query}`}
        title="Live agent tokens — open the owner's tokens on the Tokens tab"
      >
        {row.live_tokens}
      </AppLink>
    )
  }
  return <small>0</small>
}

export interface AgentColumnHandlers {
  onOpen: (row: AdminAgentRow) => void
  brand: string
}

export function agentColumns(h: AgentColumnHandlers): Column<AdminAgentRow>[] {
  return [
    {
      id: 'agent',
      header: 'Agent',
      cell: (r) => <AgentCell row={r} brand={h.brand} onOpen={h.onOpen} />,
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
      header: SHARING_FIELD,
      headTitle:
        "Groups granted this agent — each member uses it with their own access, limited to the agent's",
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
  onTransfer: (row: AdminAgentRow) => void
  onDelete: (row: AdminAgentRow) => void
  busy: (row: AdminAgentRow) => boolean
  brand: string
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
  const menu: OverflowMenuItem[] =
    !row.is_default && row.owner_state !== 'system'
      ? [
          { label: 'Transfer ownership…', disabled: busy, onSelect: () => h.onTransfer(row) },
          { label: 'Delete', danger: true, disabled: busy, onSelect: () => h.onDelete(row) },
        ]
      : []
  return (
    <div className="tw:flex tw:items-center tw:gap-2">
      {row.is_default && (
        <small
          className="tw:whitespace-nowrap"
          title="The built-in agent is the plain chat's identity; it lives and dies with the account"
        >
          Built in · stays with the account
        </small>
      )}
      {!row.is_default && row.owner_state === 'system' && (
        <small
          className="tw:whitespace-nowrap"
          title="A platform component running as an agent — not a person's to delete"
        >
          Part of the platform
        </small>
      )}
      <span className="tw:ml-auto tw:flex tw:items-center tw:gap-2">
        <RowActions actions={actions} />
        <OverflowMenu
          label={`More actions for “${agentName(row, h.brand)}”`}
          variant="invisible"
          items={menu}
        />
      </span>
    </div>
  )
}

export const AGENT_ACTIONS_COLUMN: ActionsColumn = { className: '', headClassName: '' }

export function agentRowClassName(row: AdminAgentRow, targetId: string): string | undefined {
  return row.id === targetId ? 'is-target' : undefined
}

export function headCount(total: number, owners: number): string {
  return `${pluralize(total, 'agent', 'agents')} · ${pluralize(owners, 'owner', 'owners')}`
}

export function leaverText(count: number, tokens: number) {
  return (
    <>
      <strong>{pluralize(count, 'agent belongs', 'agents belong')} to people who have left</strong>{' '}
      — deactivating an account does not touch its agents. Transfer each one to someone else or
      delete it from its row menu.{' '}
      {tokens > 0
        ? `${pluralize(tokens, 'agent token', 'agent tokens')} minted for them ${pluralWord(tokens, 'is', 'are')} still live. They are refused while the account is deactivated and would work again the day it is reactivated — revoke them here to close that.`
        : 'None of them holds a live token.'}
    </>
  )
}

export const PENDING_UNREADABLE_TEXT =
  "Share requests couldn't be loaded, so waiting requests aren't shown. Reload to try again."
