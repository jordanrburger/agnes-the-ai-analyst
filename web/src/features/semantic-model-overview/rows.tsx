import { Badge } from '@keboola/design'
import type { ReactNode } from 'react'
import { AppLink, type Column } from '../../patterns'
import { crossHref, objectHref } from './links'
import type { OverviewRow, OverviewTab, SemanticModelOverview } from './types'

const MUTED = 'tw:text-muted-foreground'

const dash = <span className={MUTED}>—</span>

function column(id: string, header: string, headTitle?: string): Column<OverviewRow> {
  return { id, header, headTitle, cell: (row) => row.cells[id] }
}

export const TAB_COLUMNS: Record<OverviewTab, Column<OverviewRow>[]> = {
  datasets: [
    column('name', 'Name'),
    column('source', 'Source'),
    column('fields', 'Fields'),
    column('description', 'Description'),
    column('related', 'Related'),
  ],
  metrics: [
    column('name', 'Name'),
    column('description', 'Description'),
    column('dialects', 'Dialects'),
    column('related', 'Related'),
  ],
  constraints: [
    column('name', 'Name'),
    column('type', 'Type'),
    column('rule', 'Rule'),
    column(
      'severity',
      'Severity',
      'Error makes validate-query report valid: false; warning is recorded for reference. Neither ever blocks a query — enforcement is soft.',
    ),
    column('metrics', 'Metrics'),
  ],
  relationships: [
    column('name', 'Name'),
    column('from', 'From'),
    column('to', 'To'),
    column('columns', 'Columns'),
  ],
  glossary: [
    column('term', 'Term'),
    column('definition', 'Definition'),
    column('see_also', 'See also'),
  ],
}

function dataset(
  slug: string,
  name: string,
  linkable: boolean,
  modelId: string | undefined,
): ReactNode {
  return linkable ? (
    <AppLink href={objectHref(slug, 'dataset', name, modelId)}>{name}</AppLink>
  ) : (
    name
  )
}

export function overviewRows(
  overview: SemanticModelOverview,
  modelId: string | undefined,
): OverviewRow[] {
  const { slug } = overview
  switch (overview.active_tab) {
    case 'datasets':
      return overview.datasets.map((d) => ({
        key: d.name,
        cells: {
          name: <AppLink href={objectHref(slug, 'dataset', d.name, modelId)}>{d.name}</AppLink>,
          source: d.source ?? dash,
          fields: d.field_count,
          description: d.description ?? '',
          related: (
            <AppLink href={crossHref(slug, 'metrics', d.name, modelId)}>
              metrics on this dataset →
            </AppLink>
          ),
        },
      }))
    case 'metrics':
      return overview.metrics.map((m) => ({
        key: m.name,
        cells: {
          name: <AppLink href={objectHref(slug, 'metric', m.name, modelId)}>{m.name}</AppLink>,
          description: m.description ?? '',
          dialects: (
            <span className="tw:flex tw:flex-wrap tw:gap-1">
              {m.dialects.map((dialect) => (
                <Badge key={dialect} variant="pill" color="gray-inverse">
                  {dialect}
                </Badge>
              ))}
            </span>
          ),
          related: (
            <AppLink href={crossHref(slug, 'constraints', m.name, modelId)}>
              constraints on this metric →
            </AppLink>
          ),
        },
      }))
    case 'constraints':
      return overview.constraints.map((c) => ({
        key: c.name,
        cells: {
          name: <AppLink href={objectHref(slug, 'constraint', c.name, modelId)}>{c.name}</AppLink>,
          type: c.constraint_type ?? dash,
          rule: <code className="tw:text-xs">{c.rule}</code>,
          severity: (
            <Badge
              variant="pill"
              color={c.severity.toLowerCase() === 'error' ? 'orange-inverse' : 'amber-inverse'}
              data-severity={c.severity}
            >
              {c.severity}
            </Badge>
          ),
          metrics: c.metrics.join(', '),
        },
      }))
    case 'relationships':
      return overview.relationships.map((r) => ({
        key: r.name,
        cells: {
          name: (
            <AppLink href={objectHref(slug, 'relationship', r.name, modelId)}>{r.name}</AppLink>
          ),
          from: dataset(slug, r.from_name, r.from_linkable, modelId),
          to: dataset(slug, r.to_name, r.to_linkable, modelId),
          columns: `${r.from_columns.join(', ')} = ${r.to_columns.join(', ')}`,
        },
      }))
    case 'glossary':
      return overview.glossary.map((g) => ({
        key: g.term,
        cells: {
          term: <AppLink href={objectHref(slug, 'glossary', g.term, modelId)}>{g.term}</AppLink>,
          definition: g.definition ?? '',
          see_also: g.see_also.join(', '),
        },
      }))
  }
}
