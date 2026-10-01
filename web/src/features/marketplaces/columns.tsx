import { Badge, StatusDot, Truncated } from '@keboola/design'
import { RowActions, type Column, type RowAction } from '../../patterns'
import { fmtDate, shortRef, shortSha } from './format'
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
      <Badge color="red" title={m.last_error}>
        failed {fmtDate(m.last_synced_at)}
      </Badge>
    )
  }
  if (m.last_synced_at) {
    return (
      <>
        <StatusDot status="success" /> {fmtDate(m.last_synced_at)}
      </>
    )
  }
  return <span>never</span>
}

function MarketplaceCell({ m }: { m: Marketplace }) {
  return (
    <>
      <code>{m.id}</code>
      {m.name && (
        <>
          <br />
          <small>{m.name}</small>
        </>
      )}
    </>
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
        color="gray"
        title="Content ships with Agnes and is re-seeded on boot — there is no git remote to sync from"
      >
        bundled
      </Badge>
    )
  }
  return (
    <>
      <code>
        <Truncated text={m.url} title={m.url} noTooltip />
      </code>
      {m.ref ? (
        <>
          <br />
          <Badge
            color="amber"
            title={`Pinned to ${m.ref} — nightly/manual syncs stay here regardless of upstream changes`}
          >
            pinned: {shortRef(m.ref)}
          </Badge>
        </>
      ) : m.branch ? (
        <>
          <br />
          <Badge color="blue" title={`Tracks branch ${m.branch}`}>
            branch: {m.branch}
          </Badge>
        </>
      ) : null}
    </>
  )
}

function TokenCell({ m }: { m: Marketplace }) {
  const title = m.has_token
    ? `Authenticated via ${m.token_env || 'PAT'}${m.token_set_by ? ` — set by ${m.token_set_by}` : ''}${
        m.token_set_at ? ` on ${fmtDate(m.token_set_at)}` : ''
      }`
    : 'Public / no token'
  return (
    <>
      <span title={title}>
        <StatusDot status={m.has_token ? 'success' : 'neutral'} label={title} />
      </span>
      {m.has_token && m.token_set_by && (
        <small>
          {m.token_set_by.split('@')[0]} · {fmtDate(m.token_set_at)}
        </small>
      )}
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
      m.plugin_count > 0 ? <Badge color="green">{m.plugin_count}</Badge> : <span>0</span>,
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
    headTitle: 'Auth token persisted to .env_overlay (not the DB)',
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
