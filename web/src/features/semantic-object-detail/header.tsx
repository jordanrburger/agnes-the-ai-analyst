import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'
import type { DetailHeader, PageHeaderFact } from '../../patterns'
import { modelHref } from './links'
import type { SemanticObjectDetail } from './types'
import { pluralize } from '../../patterns/pluralize'
import { currentBrand } from '../../brand'

function status(detail: SemanticObjectDetail): DetailHeader['status'] {
  if (!detail.is_imported || detail.sync_mode !== 'detached') return undefined
  return {
    label: 'Detached',
    tone: 'paused',
    hint: `Imported from ${detail.source_label} and no longer kept in sync with it.`,
  }
}

function count(n: number, noun: string): string {
  return pluralize(n, noun)
}

function specificFacts(detail: SemanticObjectDetail): PageHeaderFact[] {
  if (detail.dataset) {
    const fields = detail.dataset.fields
    const keys = fields.filter((f) => f.role === 'Primary key').map((f) => f.name)
    return [
      { label: 'Fields', value: String(fields.length) },
      { label: 'Primary key', value: keys.length > 0 ? keys.join(', ') : 'None' },
    ]
  }
  if (detail.metric) {
    const dialects = detail.metric.expressions.map((e) => e.dialect)
    return [{ label: 'Dialects', value: dialects.length > 0 ? dialects.join(', ') : 'None' }]
  }
  if (detail.relationship) {
    return [{ label: 'Join columns', value: String(detail.relationship.from_columns.length) }]
  }
  if (detail.constraint) {
    return [
      { label: 'Severity', value: detail.constraint.severity || 'warning' },
      { label: 'Type', value: detail.constraint.constraint_type || '—' },
      { label: 'Applies to', value: count(detail.constraint.metrics.length, 'metric') },
    ]
  }
  if (detail.glossary) {
    return [{ label: 'See also', value: String(detail.glossary.see_also.length) }]
  }
  return []
}

function facts(detail: SemanticObjectDetail): PageHeaderFact[] {
  const list: PageHeaderFact[] = [
    {
      label: 'Source',
      value: detail.is_imported ? detail.source_label : `Created in ${currentBrand().full}`,
    },
  ]
  if (detail.is_imported && detail.sync_mode !== 'detached') {
    list.push(
      { label: 'Sync', value: 'Synced' },
      {
        label: 'Editing',
        value: 'Read-only',
        hint: `Imported from ${detail.source_label}. Change it in the source, not here.`,
      },
    )
  }
  list.push(...specificFacts(detail), {
    label: 'AI context',
    value: detail.ai ? 'Declared' : 'None',
  })
  return list
}

export function objectHeader(
  detail: SemanticObjectDetail,
  isAdmin: boolean,
  modelId?: string,
): DetailHeader {
  return {
    eyebrow: detail.object_type_label,
    title: detail.object_name,
    subtitle: detail.description ?? undefined,
    back: {
      href: modelHref(detail.slug, detail.back_tab, modelId),
      label: detail.model_name,
    },
    status: status(detail),
    facts: facts(detail),
    secondaryAction: detail.registry_href ? (
      <Button asChild variant="secondary">
        <AppLink href={detail.registry_href}>Open in Metrics</AppLink>
      </Button>
    ) : undefined,
    menu: isAdmin ? [{ label: 'Semantic layer health', href: '/admin/semantic-layer' }] : undefined,
  }
}
