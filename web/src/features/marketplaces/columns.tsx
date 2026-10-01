import { Badge, StatusDot } from '@keboola/design'
import type { CSSProperties } from 'react'
import { RowActions, type Column, type RowAction } from '../../patterns'
import { fmtDate, shortRef, shortSha } from './format'
import type { Marketplace } from './types'

const MUTED: CSSProperties = { color: 'var(--ds-text-muted)' }
const MONO: CSSProperties = { fontFamily: 'var(--ds-font-mono)', fontSize: 12 }
const STACK: CSSProperties = { display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }
const SMALL_MUTED: CSSProperties = { ...MUTED, fontSize: 11 }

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
      <span
        style={MUTED}
        title="Bundled content is re-seeded on boot — there is no git sync to report"
      >
        —
      </span>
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
  return <span style={MUTED}>never</span>
}

function MarketplaceCell({ m }: { m: Marketplace }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
      <span aria-hidden="true" style={{ display: 'inline-flex', color: 'var(--ds-text-muted)' }}>
        <svg
          width="16"
          height="16"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
        >
          <path d="M9 19c-5 1.5-5-2.5-7-3m14 6v-3.87a3.37 3.37 0 0 0-.94-2.61c3.14-.35 6.44-1.54 6.44-7A5.44 5.44 0 0 0 20 4.77 5.07 5.07 0 0 0 19.91 1S18.73.65 16 2.48a13.38 13.38 0 0 0-7 0C6.27.65 5.09 1 5.09 1A5.07 5.07 0 0 0 5 4.77a5.44 5.44 0 0 0-1.5 3.78c0 5.42 3.3 6.61 6.44 7A3.37 3.37 0 0 0 9 18.13V22" />
        </svg>
      </span>
      <div style={STACK}>
        <span style={{ ...MONO, fontWeight: 500 }}>{m.id}</span>
        <span style={SMALL_MUTED}>{m.name || ''}</span>
      </div>
    </div>
  )
}

function CuratorCell({ m }: { m: Marketplace }) {
  if (!m.curator_name) {
    return (
      <span style={MUTED} title="Open the Edit panel to fill in curator name + email">
        unset
      </span>
    )
  }
  return (
    <div style={STACK}>
      <span style={{ fontSize: 12 }}>{m.curator_name}</span>
      {m.curator_email && <span style={SMALL_MUTED}>{m.curator_email}</span>}
    </div>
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
      <span
        style={{
          ...MONO,
          display: 'inline-block',
          maxWidth: 220,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
          verticalAlign: 'middle',
        }}
        title={m.url}
      >
        {m.url}
      </span>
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
        <div style={{ ...SMALL_MUTED, whiteSpace: 'nowrap' }}>
          {m.token_set_by.split('@')[0]} · {fmtDate(m.token_set_at)}
        </div>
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
      m.plugin_count > 0 ? (
        <Badge color="green">{m.plugin_count}</Badge>
      ) : (
        <span style={MUTED}>0</span>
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
    cell: (m) =>
      m.last_commit_sha ? (
        <span style={MONO}>{shortSha(m.last_commit_sha)}</span>
      ) : (
        <span style={MUTED}>—</span>
      ),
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
