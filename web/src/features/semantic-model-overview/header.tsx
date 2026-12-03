import { Badge, Button } from '@keboola/design'
import { Note } from '../../patterns'
import type { PendingAction, SemanticModelOverview } from './types'
import { StatusMark } from '../../patterns/StatusMark'
import { pluralize } from '../../patterns/pluralize'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'
import { currentBrand } from '../../brand'

function detachedLabel(overview: SemanticModelOverview): string {
  if (overview.source_missing_since) return 'Detached · source no longer has this model'
  if (overview.source_changed_since_detach) return 'Detached · source changed since detach'
  return 'Detached'
}

export function modelBadges(overview: SemanticModelOverview) {
  const count = overview.warehouse_only_metric_count
  return (
    <>
      <Badge variant="pill" color="gray-inverse">
        {overview.is_imported
          ? `Imported from ${overview.source_label}`
          : `Created in ${currentBrand().full}`}
      </Badge>
      {overview.status === 'invalid' && <StatusMark tone="failed" label="Invalid" />}
      {count > 0 && (
        <Badge variant="pill" color="amber-inverse">
          {pluralize(count, 'metric runs', 'metrics run')} server-side only (warehouse dialect)
        </Badge>
      )}
      {overview.sync_mode === 'detached' && (
        <>
          <span data-sync="detached">
            <StatusMark
              tone={
                overview.source_missing_since || overview.source_changed_since_detach
                  ? 'needs-you'
                  : 'paused'
              }
              label={detachedLabel(overview)}
            />
          </span>
          <AppLink
            href={`/api/semantic-models/${encodeURIComponent(overview.slug)}.yaml`}
            download
            className={TEXT_LINK}
          >
            Export detached version
          </AppLink>
        </>
      )}
    </>
  )
}

export function modelNotice(overview: SemanticModelOverview, isAdmin: boolean) {
  const invalid = overview.status === 'invalid' && overview.validation_errors.length > 0
  const needsPostgres =
    isAdmin &&
    overview.is_imported &&
    overview.sync_mode !== 'detached' &&
    !overview.detach_available
  if (!invalid && !needsPostgres) return undefined
  return (
    <>
      {invalid && (
        <Note tone="warn">
          <strong>This document failed validation.</strong> The tabs below may be incomplete or
          stale.
          <ul>
            {overview.validation_errors.map((err, i) => (
              <li key={i}>{String(err)}</li>
            ))}
          </ul>
        </Note>
      )}
      {needsPostgres && (
        <Note tone="neutral">
          Editing an imported model requires the Postgres app-state backend
        </Note>
      )}
    </>
  )
}

export function modelActions(
  overview: SemanticModelOverview,
  isAdmin: boolean,
  request: (action: PendingAction) => void,
) {
  if (!isAdmin) return undefined
  if (overview.sync_mode === 'detached') {
    if (overview.source_missing_since) return undefined
    return (
      <Button type="button" variant="secondary" onClick={() => request('reattach')}>
        Re-attach
      </Button>
    )
  }
  if (overview.is_imported && overview.detach_available) {
    return (
      <Button type="button" variant="primary" onClick={() => request('detach')}>
        Detach to edit
      </Button>
    )
  }
  return undefined
}
