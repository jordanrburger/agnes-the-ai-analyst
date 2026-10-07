import { Badge } from '@keboola/design'
import { RowActions, type Column } from '../../patterns'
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
  if (!s.last_sync_at) return <Badge color="gray-inverse">never synced</Badge>
  const when = new Date(s.last_sync_at).toLocaleString()
  if (s.last_sync_status === 'error') {
    return (
      <>
        <Badge color="red" title={s.last_sync_error || ''}>
          ✗ failed
        </Badge>{' '}
        · {when}
      </>
    )
  }
  if (s.last_sync_status === 'ok') {
    return (
      <>
        <Badge color="green-inverse">✓ ok</Badge> · {when}
      </>
    )
  }
  if (s.last_sync_status === 'skipped') {
    return (
      <>
        <Badge color="gray-inverse" title={s.last_sync_error || ''}>
          — skipped
        </Badge>{' '}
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
      · <span title="What this source's sync looks at.">{`scanned ${s.scan_scope}`}</span>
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
    return <span title={why}>—</span>
  }
  const label = `${n} model${n === 1 ? '' : 's'}`
  if (n === 0 && s.last_sync_status === 'ok') {
    return (
      <Badge
        variant="pill"
        color="orange-inverse"
        title="Synced, but imported nothing — check this source's scope/config."
      >
        {label}
      </Badge>
    )
  }
  if (n > 0) {
    const ref = s.owned_model_source_ref || s.id
    return (
      <a
        href={`/semantic-layer?tab=models&source_ref=${encodeURIComponent(ref)}`}
        title="See the imported models."
      >
        <Badge variant="pill" color="blue-inverse">
          {label}
        </Badge>
      </a>
    )
  }
  return (
    <Badge variant="pill" color="gray-inverse" title="Nothing imported yet.">
      {label}
    </Badge>
  )
}

const KIND_COLOR: Record<string, 'blue-inverse' | 'orange-inverse' | 'green-inverse'> = {
  git: 'blue-inverse',
  upload: 'orange-inverse',
  connection: 'green-inverse',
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
      <Badge variant="pill" color={KIND_COLOR[s.kind || 'git'] ?? 'gray-inverse'}>
        {s.kind || ''}
      </Badge>
    ),
  },
  {
    id: 'adapter',
    header: 'Adapter',
    cell: (s) => <code>{s.adapter || 'native'}</code>,
  },
  {
    id: 'enabled',
    header: 'Enabled',
    cell: (s) => {
      const enabled = s.enabled !== false
      return (
        <Badge variant="pill" color={enabled ? 'green-inverse' : 'gray-inverse'}>
          {enabled ? 'Enabled' : 'Disabled'}
        </Badge>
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
    <RowActions
      actions={[
        { label: syncing ? 'Syncing…' : 'Sync now', disabled: syncing, onClick: () => onSync(s) },
        { label: enabled ? 'Disable' : 'Enable', disabled: toggling, onClick: () => onToggle(s) },
        { label: 'Delete', tone: 'danger', onClick: () => onDelete(s) },
      ]}
    />
  )
}
