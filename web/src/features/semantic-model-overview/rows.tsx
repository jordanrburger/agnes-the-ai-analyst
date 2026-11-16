import { Badge } from '@keboola/design'
import type { ReactNode } from 'react'
import { Tooltip, TooltipProvider, Truncated } from '@keboola/design'
import { Pencil, X } from '@keboola/design/icons'
import { AppLink, StatusMark, type Column } from '../../patterns'
import { IconButton } from '../../patterns/IconButton'
import { crossHref, objectHref } from './links'
import type {
  DatasetLinkActions,
  DatasetTable,
  OverviewRow,
  OverviewTab,
  SemanticModelOverview,
} from './types'

const MUTED = 'tw:text-muted-foreground'

const dash = <span className={MUTED}>—</span>

const SHOW_ON_ROW_HOVER = 'row-hover-reveal'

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

export const DATASET_COLUMNS_WITH_TABLE: Column<OverviewRow>[] = [
  column('name', 'Name'),
  column('source', 'Source'),
  column('table', 'Table'),
  column('fields', 'Fields'),
  column('description', 'Description'),
  column('related', 'Related'),
]

const UNMAPPED_REASONS: Record<string, string> = {
  no_source: 'The dataset names no source.',
  not_db_schema_table: 'Its source is not DATABASE.SCHEMA.TABLE.',
  no_registered_table: 'No registered table matches its source.',
  link_target_missing: 'The linked table is no longer registered.',
}

function tableCell(
  name: string,
  table: DatasetTable | null | undefined,
  actions?: DatasetLinkActions,
) {
  if (!table) return dash
  const manual = table.status === 'linked' && table.via === 'manual'
  const reason = UNMAPPED_REASONS[table.reason ?? ''] ?? 'No registered table matches.'
  return (
    <span className="tw:flex tw:items-center tw:gap-1">
      {table.status === 'linked' ? (
        table.table_id ? (
          <code className="tw:text-xs">{table.table_id}</code>
        ) : (
          <span className={MUTED}>Restricted table</span>
        )
      ) : (
        <TooltipProvider>
          <Tooltip tooltip={reason} placement="top" triggerAsChild>
            <span>
              <StatusMark tone="needs-you" label="Unmapped" />
            </span>
          </Tooltip>
        </TooltipProvider>
      )}
      {actions && (
        <IconButton
          variant="invisible"
          size="icon-xs"
          className={SHOW_ON_ROW_HOVER}
          label={table.status === 'linked' ? 'Change table' : 'Link table'}
          onClick={() => actions.link(name)}
        >
          <Pencil aria-hidden size={12} className="tw:text-muted-foreground" />
        </IconButton>
      )}
      {actions && manual && (
        <IconButton
          variant="invisible"
          size="icon-xs"
          className={SHOW_ON_ROW_HOVER}
          label="Remove link"
          onClick={() => actions.unlink(name)}
        >
          <X aria-hidden size={12} className="tw:text-muted-foreground" />
        </IconButton>
      )}
    </span>
  )
}

function sourceCell(source: string) {
  return (
    <span className="tw:block tw:min-w-40" style={{ maxWidth: '16rem' }}>
      <Truncated text={source} className="tw:font-mono tw:text-xs" />
    </span>
  )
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
  linkActions?: DatasetLinkActions,
): OverviewRow[] {
  const { slug } = overview
  switch (overview.active_tab) {
    case 'datasets':
      return overview.datasets.map((d) => ({
        key: d.name,
        cells: {
          name: <AppLink href={objectHref(slug, 'dataset', d.name, modelId)}>{d.name}</AppLink>,
          source: d.source ? sourceCell(d.source) : dash,
          table: tableCell(d.name, d.table, linkActions),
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
