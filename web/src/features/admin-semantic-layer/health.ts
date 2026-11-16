import type { Finding, HealthReport } from './types'

function modelHref(slug: string | null | undefined, modelId: string): string | null {
  return slug
    ? `/semantic-layer/${encodeURIComponent(slug)}?model_id=${encodeURIComponent(modelId)}`
    : null
}

const UNMAPPED_REASONS: Record<string, string> = {
  no_source: 'The dataset names no source.',
  not_db_schema_table: 'Its source is not DATABASE.SCHEMA.TABLE, so no table matches.',
  no_registered_table: 'No registered table matches its source.',
  link_target_missing: 'The table it was linked to is no longer registered.',
  link_dataset_missing: 'The model no longer has the dataset this link was set for.',
}

export function healthFindings(report: HealthReport): Finding[] {
  const muted = new Set(report.mutes.map((mute) => mute.scope))
  const sourceMuted = (id: string) => muted.has(`source:${id}`)
  const metricsMuted = muted.has('domain:metrics')
  const findings: Finding[] = []
  const add = (finding: Omit<Finding, 'id'>) =>
    findings.push({ ...finding, id: `${findings.length}:${finding.check}:${finding.subject}` })

  for (const source of report.sources) {
    const subject = source.name || source.source_id
    if (source.last_sync_status === 'error') {
      add({
        check: 'Sync failure',
        subject,
        detail: source.last_sync_error || 'unknown error',
        href: null,
        muted: sourceMuted(source.source_id),
      })
    } else if (source.last_sync_status === 'ok' && source.owned_model_count === 0) {
      add({
        check: 'Synced but imported nothing',
        subject,
        detail: `${source.scan_scope ? `Scanned ${source.scan_scope} — ` : ''}check this source's scope/config`,
        href: null,
        muted: sourceMuted(source.source_id),
      })
    } else if (source.last_sync_status === 'skipped') {
      add({
        check: 'Not syncing (skipped)',
        subject,
        detail: source.last_sync_error || 'reason not recorded',
        href: null,
        muted: sourceMuted(source.source_id),
      })
    }
  }
  for (const model of report.orphaned_models) {
    add({
      check: 'Source is gone',
      subject: model.slug || model.model_id,
      detail: `source_ref ${model.source_ref} no longer exists`,
      href: modelHref(model.slug, model.model_id),
      muted: false,
    })
  }
  for (const binding of report.orphaned_table_bindings) {
    const metric = binding.binding === 'metric'
    add({
      check: 'Bound to a deleted/renamed table',
      subject: metric ? binding.name || binding.metric_id || '' : binding.table_id || '',
      detail: metric
        ? `Missing table(s): ${(binding.missing_tables ?? []).join(', ')}`
        : `${binding.column_count ?? 0} profiled column(s) orphaned`,
      href: null,
      muted: false,
    })
  }
  for (const dataset of report.unmapped_datasets) {
    add({
      check: 'Dataset with no registered table',
      subject: `${dataset.slug || dataset.model_id} / ${dataset.dataset}`,
      detail: UNMAPPED_REASONS[dataset.reason] ?? dataset.reason,
      href: modelHref(dataset.slug, dataset.model_id),
      muted: false,
    })
  }
  for (const model of report.invalid_models) {
    add({
      check: 'Failed validation',
      subject: model.slug || model.model_id,
      detail: Array.isArray(model.validation_errors)
        ? model.validation_errors.map(String).join('; ')
        : String(model.validation_errors ?? ''),
      href: modelHref(model.slug, model.model_id),
      muted: false,
    })
  }
  for (const metric of report.metrics_missing_description) {
    add({
      check: 'No description',
      subject: metric.name ?? '',
      detail: '',
      href: null,
      muted: metricsMuted,
    })
  }
  for (const dupe of report.duplicate_metric_names) {
    add({
      check: 'Same name, different formula',
      subject: dupe.name,
      detail: `${dupe.expressions?.length ?? 0} different formula(s)`,
      href: null,
      muted: metricsMuted,
    })
  }
  for (const metric of report.metrics_missing_relationships) {
    add({
      check: 'No declared relationship',
      subject: metric.metric_name ?? '',
      detail: `Spans ${(metric.datasets ?? []).join(', ')}`,
      href: null,
      muted: metricsMuted,
    })
  }
  for (const metric of report.metrics_fail_to_execute) {
    add({
      check: 'SQL fails to run',
      subject: metric.name || metric.metric_id,
      detail: metric.error || 'unknown error',
      href: null,
      muted: metricsMuted,
    })
  }
  return findings
}
