import { AppLink } from '../../patterns/AppLink'
import { Badge } from '@keboola/design'
import { RowActions, StatusMark, Timestamp, type Column } from '../../patterns'
import type { SemanticSource } from './types'
import { pluralize } from '../../patterns/pluralize'
import { DEFAULT_SYNC_INTERVAL_HOURS, intervalLabel, settingsFromSource } from './modelSelection'

export function searchText(s: SemanticSource): string[] {
  return [s.name ?? '', s.kind ?? '', s.adapter ?? '']
}

function fmtLastSync(s: SemanticSource) {
  if (!s.last_sync_at) return <StatusMark tone="scheduled" label="Never synced" />
  const when = <Timestamp value={s.last_sync_at} />
  if (s.last_sync_status === 'error') {
    return (
      <>
        <span title={s.last_sync_error || ''}>
          <StatusMark tone="failed" label="Failed" />
        </span>{' '}
        · {when}
      </>
    )
  }
  if (s.last_sync_status === 'ok') {
    return (
      <>
        <StatusMark tone="ready" label="Synced" /> · {when}
      </>
    )
  }
  if (s.last_sync_status === 'skipped') {
    return (
      <>
        <span title={s.last_sync_error || ''}>
          <StatusMark tone="nothing-new" label="Skipped" />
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
      · <span title="What this source's sync looks at.">{`scanned ${s.scan_scope}`}</span>
    </>
  )
}

function fmtSchedule(s: SemanticSource) {
  const hours = settingsFromSource(s).sync_interval_hours
  if (hours === DEFAULT_SYNC_INTERVAL_HOURS) return null
  return (
    <>
      {' '}
      ·{' '}
      <span title="How often the scheduled sync imports this source.">{intervalLabel(hours)}</span>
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
  const label = pluralize(n, 'model')
  if (n === 0 && s.last_sync_status === 'ok') {
    return (
      <span title="Synced, but imported nothing — check this source's scope/config.">
        <StatusMark tone="needs-you" label="Nothing imported" />
      </span>
    )
  }
  if (n > 0) {
    const ref = s.owned_model_source_ref || s.id
    return (
      <AppLink
        href={`/semantic-layer?tab=models&source_ref=${encodeURIComponent(ref)}`}
        title="See the imported models."
      >
        {label}
      </AppLink>
    )
  }
  return (
    <span className="tw:text-muted-foreground" title="Nothing imported yet.">
      {label}
    </span>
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
        <StatusMark tone={enabled ? 'ready' : 'stopped'} label={enabled ? 'Enabled' : 'Disabled'} />
      )
    },
  },
  {
    id: 'last_sync',
    header: 'Last sync',
    cell: (s) => (
      <>
        {fmtLastSync(s)}
        {fmtSchedule(s)}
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
  onToken?: (s: SemanticSource) => void,
  onEdit?: (s: SemanticSource) => void,
) {
  const enabled = s.enabled !== false
  return (
    <RowActions
      actions={[
        { label: syncing ? 'Syncing…' : 'Sync now', disabled: syncing, onClick: () => onSync(s) },
        ...(onEdit ? [{ label: 'Edit', onClick: () => onEdit(s) }] : []),
        { label: enabled ? 'Disable' : 'Enable', disabled: toggling, onClick: () => onToggle(s) },
        ...(onToken && s.kind === 'git'
          ? [
              {
                label: s.secret_stored ? 'Replace token' : 'Set token',
                onClick: () => onToken(s),
              },
            ]
          : []),
        { label: 'Delete', tone: 'danger', onClick: () => onDelete(s) },
      ]}
    />
  )
}
