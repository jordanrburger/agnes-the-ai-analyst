import type { Column } from '../../patterns'
import type { SemanticSource } from './types'

export function matchesFilter(s: SemanticSource, filter: string): boolean {
  const q = filter.trim().toLowerCase()
  if (!q) return true
  return (
    (s.name ?? '').toLowerCase().includes(q) ||
    (s.kind ?? '').toLowerCase().includes(q) ||
    (s.adapter ?? '').toLowerCase().includes(q)
  )
}

function fmtLastSync(s: SemanticSource) {
  if (!s.last_sync_at) return <span className="ss-status-none">never synced</span>
  const when = new Date(s.last_sync_at).toLocaleString()
  if (s.last_sync_status === 'error') {
    return (
      <>
        <span className="ss-status-error" title={s.last_sync_error || ''}>
          ✗ failed
        </span>{' '}
        · {when}
      </>
    )
  }
  if (s.last_sync_status === 'ok') {
    return (
      <>
        <span className="ss-status-ok">✓ ok</span> · {when}
      </>
    )
  }
  if (s.last_sync_status === 'skipped') {
    return (
      <>
        <span className="ss-status-none" title={s.last_sync_error || ''}>
          — skipped
        </span>{' '}
        · {when}
      </>
    )
  }
  return <>{when}</>
}

function fmtScanScope(s: SemanticSource) {
  if (typeof s.scan_scope !== 'string' || !s.scan_scope) return null
  return (
    <>
      {' '}
      ·{' '}
      <span
        className="ss-scope"
        title="What this source's sync looks at."
      >{`scanned ${s.scan_scope}`}</span>
    </>
  )
}

function fmtOwnedModels(s: SemanticSource) {
  const n = s.owned_model_count
  if (typeof n !== 'number') {
    const why =
      n === null
        ? "Cannot determine — this source's provenance could not be resolved. See the server log."
        : 'Not reported by this server.'
    return (
      <span className="ss-models-unknown" title={why}>
        —
      </span>
    )
  }
  const label = `${n} model${n === 1 ? '' : 's'}`
  if (n === 0 && s.last_sync_status === 'ok') {
    return (
      <span
        className="ss-models ss-models-empty"
        title="Synced, but imported nothing — check this source's scope/config."
      >
        {label}
      </span>
    )
  }
  if (n > 0) {
    const ref = s.owned_model_source_ref || s.id
    return (
      <a
        className="ss-models ss-models-neutral ss-models-link"
        href={`/semantic-layer?tab=models&source_ref=${encodeURIComponent(ref)}`}
        title="See the imported models."
      >
        {label}
      </a>
    )
  }
  return (
    <span className="ss-models ss-models-neutral" title="Nothing imported yet.">
      {label}
    </span>
  )
}

export const SEMANTIC_SOURCE_COLUMNS: Column<SemanticSource>[] = [
  {
    id: 'name',
    header: 'Name',
    cell: (s) => <>{s.name || s.id}</>,
  },
  {
    id: 'kind',
    header: 'Kind',
    cell: (s) => (
      <span className={'ss-kind-pill ss-kind-' + (s.kind || 'git')}>{s.kind || ''}</span>
    ),
  },
  {
    id: 'adapter',
    header: 'Adapter',
    cell: (s) => <span className="ss-adapter">{s.adapter || 'native'}</span>,
  },
  {
    id: 'enabled',
    header: 'Enabled',
    cell: (s) => {
      const enabled = s.enabled !== false
      return (
        <span className={'ss-status-pill' + (enabled ? '' : ' ss-status-disabled')}>
          {enabled ? 'Enabled' : 'Disabled'}
        </span>
      )
    },
  },
  {
    id: 'last_sync',
    header: 'Last sync',
    cell: (s) => (
      <>
        {fmtLastSync(s)}
        {fmtScanScope(s)}
      </>
    ),
  },
  {
    id: 'models',
    header: 'Models',
    cell: (s) => fmtOwnedModels(s),
  },
]

export function semanticSourceRowActions(
  s: SemanticSource,
  onSync: (s: SemanticSource) => void,
  onToggle: (s: SemanticSource) => void,
  onDelete: (s: SemanticSource) => void,
  syncing: boolean,
  toggling: boolean,
) {
  const enabled = s.enabled !== false
  return (
    <div className="row-actions">
      <button
        className="icon-btn"
        data-act="sync"
        data-id={s.id}
        disabled={syncing}
        onClick={() => onSync(s)}
      >
        {syncing ? 'Syncing…' : 'Sync now'}
      </button>
      <button
        className="icon-btn"
        data-act="toggle"
        data-id={s.id}
        disabled={toggling}
        onClick={() => onToggle(s)}
      >
        {enabled ? 'Disable' : 'Enable'}
      </button>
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
