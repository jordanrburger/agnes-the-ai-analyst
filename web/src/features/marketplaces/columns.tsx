import { Badge, StatusDot, Truncated } from '@keboola/design'
import { GitForkIcon, PackageIcon } from '@keboola/design/icons'
import { RowActions, type Column, type RowAction } from '../../patterns'
import { fmtDate, fmtDay, safeHttpUrl, shortRef, shortSha, urlParts } from './format'
import type { Marketplace } from './types'

export function matchesFilter(m: Marketplace, filter: string): boolean {
  const q = filter.trim().toLowerCase()
  if (!q) return true
  return (
    (m.id ?? '').toLowerCase().includes(q) ||
    (m.name ?? '').toLowerCase().includes(q) ||
    (m.url ?? '').toLowerCase().includes(q)
  )
}

function LastSync({ m }: { m: Marketplace }) {
  if (m.is_builtin) {
    return (
      <span title="Bundled content is re-seeded on boot — there is no git sync to report">—</span>
    )
  }
  if (m.last_error) {
    return (
      <Badge variant="pill" color="red" title={m.last_error}>
        failed {fmtDate(m.last_synced_at)}
      </Badge>
    )
  }
  if (m.last_synced_at) {
    return (
      <span className="tw:inline-flex tw:items-center tw:gap-1.5 tw:whitespace-nowrap">
        <StatusDot status="success" size="large" className="tw:size-2.5" />
        {fmtDate(m.last_synced_at)}
      </span>
    )
  }
  return <span>never</span>
}

function MarketplaceCell({ m }: { m: Marketplace }) {
  return (
    <span className="tw:flex tw:items-center tw:gap-2.5">
      <span className="tw:inline-flex tw:size-8 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-md tw:bg-muted tw:text-muted-foreground">
        {m.is_builtin ? (
          <PackageIcon className="tw:size-4" aria-hidden="true" />
        ) : (
          <GitForkIcon className="tw:size-4" aria-hidden="true" />
        )}
      </span>
      <span className="tw:flex tw:min-w-0 tw:flex-col">
        <span className="tw:font-mono tw:text-xs tw:font-semibold tw:whitespace-nowrap">
          {m.id}
        </span>
        {m.name && <small className="tw:text-muted-foreground">{m.name}</small>}
      </span>
    </span>
  )
}

function CuratorCell({ m }: { m: Marketplace }) {
  if (!m.curator_name) {
    return <span title="Open the Edit panel to fill in curator name + email">unset</span>
  }
  return (
    <>
      {m.curator_name}
      {m.curator_email && (
        <>
          <br />
          <small>{m.curator_email}</small>
        </>
      )}
    </>
  )
}

function UrlCell({ m }: { m: Marketplace }) {
  if (m.is_builtin) {
    return (
      <Badge
        variant="pill"
        color="gray-inverse"
        title="Content ships with Agnes and is re-seeded on boot — there is no git remote to sync from"
      >
        bundled
      </Badge>
    )
  }
  const href = safeHttpUrl(m.url)
  const parts = urlParts(m.url)
  const label = (
    <span className="tw:flex tw:min-w-40 tw:flex-col" style={{ maxWidth: '16rem' }} title={m.url}>
      <Truncated text={parts?.name ?? m.url} noTooltip className="tw:font-mono tw:text-xs" />
      {parts?.context ? (
        <Truncated text={parts.context} noTooltip className="tw:text-xs tw:text-muted-foreground" />
      ) : null}
    </span>
  )
  return (
    <>
      {href ? (
        <a href={href} target="_blank" rel="noopener noreferrer" className="tw:block">
          {label}
        </a>
      ) : (
        label
      )}
      {m.ref ? (
        <>
          <Badge
            variant="pill"
            color="amber-inverse"
            title={`Pinned to ${m.ref} — nightly/manual syncs stay here regardless of upstream changes`}
          >
            pinned: {shortRef(m.ref)}
          </Badge>
        </>
      ) : m.branch ? (
        <>
          <Badge variant="pill" color="blue-inverse" title={`Tracks branch ${m.branch}`}>
            branch: {m.branch}
          </Badge>
        </>
      ) : null}
    </>
  )
}

export function tokenExpiryLabel(m: Marketplace): string | null {
  if (!m.has_token) return null
  if (m.token_expiry_status === 'expired') return `expired ${fmtDay(m.token_expires_at)}`
  if (m.token_expiry_status === 'expiring') {
    const days = m.token_expires_in_days ?? 0
    return days <= 0 ? 'expires today' : `expires in ${days} day${days === 1 ? '' : 's'}`
  }
  if (m.token_expiry_status === 'ok') return `expires ${fmtDay(m.token_expires_at)}`
  return 'expiry not recorded'
}

function TokenCell({ m }: { m: Marketplace }) {
  const expiry = tokenExpiryLabel(m)
  const title = m.has_token
    ? `Authenticated via ${m.token_env || 'PAT'}${m.token_set_by ? ` — set by ${m.token_set_by}` : ''}${
        m.token_set_at ? ` on ${fmtDate(m.token_set_at)}` : ''
      }${expiry ? ` — ${expiry}` : ''}`
    : 'Public / no token'
  const alert = m.token_expiry_status === 'expired' || m.token_expiry_status === 'expiring'
  return (
    <>
      <span title={title}>
        <StatusDot
          status={m.has_token ? (alert ? 'warning' : 'success') : 'neutral'}
          size="large"
          label={title}
          className={m.has_token ? 'tw:size-2.5' : 'tw:size-2.5 tw:bg-border'}
        />
      </span>
      {m.has_token && m.token_set_by && (
        <small>
          {m.token_set_by.split('@')[0]} · {fmtDate(m.token_set_at)}
        </small>
      )}
      {alert && expiry && (
        <Badge
          variant="pill"
          color={m.token_expiry_status === 'expired' ? 'red' : 'amber-inverse'}
          title="Rotate the token in Edit and record the new expiry; the nightly sync fails once the host rejects the old one"
        >
          token {expiry}
        </Badge>
      )}
      {m.has_token && m.token_expiry_status === 'ok' && expiry && <small>{expiry}</small>}
    </>
  )
}

export const MARKETPLACE_COLUMNS: Column<Marketplace>[] = [
  { id: 'marketplace', header: 'Marketplace', cell: (m) => <MarketplaceCell m={m} /> },
  {
    id: 'curator',
    header: 'Curator',
    headTitle: "Person accountable for this marketplace's content",
    cell: (m) => <CuratorCell m={m} />,
  },
  { id: 'url', header: 'URL', cell: (m) => <UrlCell m={m} /> },
  {
    id: 'plugins',
    header: 'Plugins',
    headTitle: 'Plugins discovered in .claude-plugin/marketplace.json on last sync',
    cell: (m) =>
      m.plugin_count > 0 ? (
        <Badge variant="pill" color="green-inverse">
          {m.plugin_count}
        </Badge>
      ) : (
        <span>0</span>
      ),
  },
  {
    id: 'last_sync',
    header: 'Last sync',
    cell: (m) => <LastSync m={m} />,
  },
  {
    id: 'commit',
    header: 'Commit',
    cell: (m) => (m.last_commit_sha ? <code>{shortSha(m.last_commit_sha)}</code> : <span>—</span>),
  },
  {
    id: 'token',
    header: 'Token',
    headTitle:
      'Auth token persisted to the instance vault (never the DB), who set it, and when it expires',
    cell: (m) => <TokenCell m={m} />,
  },
]

export function marketplaceRowActions(
  m: Marketplace,
  onSync: (m: Marketplace) => void,
  onDetails: (m: Marketplace) => void,
  onEdit: (m: Marketplace) => void,
  onDelete: (m: Marketplace) => void,
  syncing: boolean,
) {
  const actions: RowAction[] = []
  if (!m.is_builtin)
    actions.push({
      label: syncing ? 'Syncing…' : 'Sync now',
      tone: 'primary',
      disabled: syncing,
      onClick: () => onSync(m),
    })
  actions.push({ label: 'Details', onClick: () => onDetails(m) })
  actions.push({ label: 'Edit', onClick: () => onEdit(m) })
  if (!m.is_builtin) actions.push({ label: 'Delete', tone: 'danger', onClick: () => onDelete(m) })
  return <RowActions actions={actions} />
}
