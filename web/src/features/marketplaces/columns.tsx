import type { Column } from '../../patterns'
import { fmtDate, shortRef, shortSha } from './format'
import type { Marketplace } from './types'

const MUTED = { color: 'var(--text-secondary, #9ca3af)' } as const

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
        className="mp-muted"
        title="Bundled content is re-seeded on boot — there is no git sync to report"
      >
        —
      </span>
    )
  }
  if (m.last_error) {
    return (
      <span className="mp-err-badge" title={m.last_error}>
        failed {fmtDate(m.last_synced_at)}
      </span>
    )
  }
  if (m.last_synced_at) {
    return (
      <>
        <span className="mp-ok-dot">●</span> {fmtDate(m.last_synced_at)}
      </>
    )
  }
  return <span className="mp-muted">never</span>
}

function MarketplaceCell({ m }: { m: Marketplace }) {
  return (
    <div className="mp-cell">
      <div className="mp-avatar">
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
      </div>
      <div className="mp-meta">
        <span className="slug">{m.id}</span>
        <span className="name">{m.name || ''}</span>
      </div>
    </div>
  )
}

function CuratorCell({ m }: { m: Marketplace }) {
  if (!m.curator_name) {
    return (
      <span className="mp-muted" title="Open the Edit panel to fill in curator name + email">
        unset
      </span>
    )
  }
  return (
    <div className="mp-curator-cell">
      <span className="name">{m.curator_name}</span>
      {m.curator_email && <span className="email">{m.curator_email}</span>}
    </div>
  )
}

function UrlCell({ m }: { m: Marketplace }) {
  if (m.is_builtin) {
    return (
      <span
        className="mp-builtin-pill"
        title="Content ships with Agnes and is re-seeded on boot — there is no git remote to sync from"
      >
        bundled
      </span>
    )
  }
  return (
    <>
      <span className="mp-url" title={m.url}>
        {m.url}
      </span>
      {m.ref ? (
        <>
          <br />
          <span
            className="mp-ref-pill"
            title={`Pinned to ${m.ref} — nightly/manual syncs stay here regardless of upstream changes`}
          >
            pinned: {shortRef(m.ref)}
          </span>
        </>
      ) : m.branch ? (
        <>
          <br />
          <span className="mp-branch-pill" title={`Tracks branch ${m.branch}`}>
            branch: {m.branch}
          </span>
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
      <span className={'mp-token-dot' + (m.has_token ? ' has-token' : '')} title={title} />
      {m.has_token && m.token_set_by && (
        <div className="mp-muted" style={{ fontSize: '11px', whiteSpace: 'nowrap' }}>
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
        <span className="mp-plugin-count">{m.plugin_count}</span>
      ) : (
        <span className="mp-muted">0</span>
      ),
  },
  {
    id: 'last_sync',
    header: 'Last sync',
    className: 'date-cell',
    cell: (m) => <LastSync m={m} />,
  },
  {
    id: 'commit',
    header: 'Commit',
    className: 'mp-sha',
    cell: (m) => (m.last_commit_sha ? shortSha(m.last_commit_sha) : <span style={MUTED}>—</span>),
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
  return (
    <div className="row-actions">
      {!m.is_builtin && (
        <button className="icon-btn primary" disabled={syncing} onClick={() => onSync(m)}>
          {syncing ? 'Syncing…' : 'Sync now'}
        </button>
      )}
      <button className="icon-btn" onClick={() => onDetails(m)}>
        Details
      </button>
      <button className="icon-btn" onClick={() => onEdit(m)}>
        Edit
      </button>
      {!m.is_builtin && (
        <button className="icon-btn danger" onClick={() => onDelete(m)}>
          Delete
        </button>
      )}
    </div>
  )
}
