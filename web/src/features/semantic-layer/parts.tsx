import { AppLink } from '../../patterns/AppLink'
import { Badge, Button, Select, type SelectItem } from '@keboola/design'
import type { ReactNode } from 'react'
import { FactList, IndexCardLink, StateView, type Column, type Fact } from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { metricName } from './filter'
import type { LayerMetric, LayerModel, LayerSort, LayerTab, LayerTerm } from './types'
import { StatusMark } from '../../patterns/StatusMark'
import { useLookNext } from '../../patterns/look'
import { pluralize } from '../../patterns/pluralize'

const SORT_ITEMS: SelectItem[] = [
  { value: 'name_asc', label: 'A → Z' },
  { value: 'name_desc', label: 'Z → A' },
]

export function LayerSortControl({
  value,
  onChange,
}: {
  value: LayerSort
  onChange: (sort: LayerSort) => void
}) {
  return (
    <div className="tw:w-36">
      <Select
        aria-label={`Sort definitions ${SORT_ITEMS.find((item) => item.value === value)?.label ?? ''}`}
        items={SORT_ITEMS}
        value={value}
        onValueChange={(next) => onChange(next === 'name_desc' ? 'name_desc' : 'name_asc')}
      />
    </div>
  )
}

function modelCounts(m: LayerModel): string {
  const c = m.counts
  return [
    c.datasets ? pluralize(c.datasets, 'dataset') : null,
    c.metrics ? pluralize(c.metrics, 'metric') : null,
    c.constraints ? pluralize(c.constraints, 'constraint') : null,
    c.relationships ? pluralize(c.relationships, 'relationship') : null,
    c.glossary ? pluralize(c.glossary, 'glossary term') : null,
  ]
    .filter(Boolean)
    .join(' · ')
}

export function modelHref(m: LayerModel, pinned: boolean): string {
  const base = `/semantic-layer/${encodeURIComponent(m.slug)}`
  return pinned && m.id ? `${base}?model_id=${encodeURIComponent(m.id)}` : base
}

function ModelBadges({ model }: { model: LayerModel }) {
  const invalid = model.status === 'invalid'
  const tags = invalid ? [] : model.dialects
  if (!model.is_imported && !invalid && tags.length === 0) return null
  return (
    <span className="tw:flex tw:flex-col tw:gap-1">
      <span className="tw:flex tw:flex-wrap tw:gap-1">
        {tags.map((d) => (
          <Badge key={d} variant="pill" color="gray-inverse">
            {d}
          </Badge>
        ))}
        {model.is_imported && (
          <Badge variant="pill" color="gray-inverse">
            Imported from {model.source_label}
          </Badge>
        )}
        {invalid && <StatusMark tone="failed" label="Invalid" />}
      </span>
      {invalid && model.validation_errors.length > 0 && (
        <span className="tw:flex tw:flex-col">
          {model.validation_errors.map((err) => (
            <span key={err}>{err}</span>
          ))}
        </span>
      )}
    </span>
  )
}

export function modelCard(pinned: boolean) {
  return (m: LayerModel) => (
    <IndexCardLink
      href={modelHref(m, pinned)}
      title={m.name}
      description={m.description || undefined}
      detail={
        <>
          {modelCounts(m)}
          <ModelBadges model={m} />
        </>
      }
    />
  )
}

export const MODEL_COLUMNS: Column<LayerModel>[] = [
  { id: 'name', header: 'Model', cell: (m) => m.name },
]

function SourceBadge({ source }: { source: string }) {
  return (
    <Badge variant="pill" color="gray-inverse">
      {source}
    </Badge>
  )
}

function NameCell({ name, text }: { name: ReactNode; text: string }) {
  return (
    <span className="tw:flex tw:flex-col tw:gap-0.5">
      <span className="tw:font-semibold">{name}</span>
      {text && <span className="tw:text-sm tw:text-muted-foreground">{text}</span>}
    </span>
  )
}

export const METRIC_COLUMNS: Column<LayerMetric>[] = [
  {
    id: 'name',
    header: 'Metric',
    cell: (m) => <NameCell name={metricName(m)} text={m.description_text} />,
  },
  { id: 'defined_in', header: 'Defined in', cell: (m) => m.defined_in_label },
  {
    id: 'source',
    header: 'Source',
    cell: (m) => (
      <span className="tw:flex tw:flex-wrap tw:gap-1">
        <SourceBadge source={m.source} />
        {m.tables.length > 0 && (
          <Badge variant="pill" color="gray-inverse">
            JOIN
          </Badge>
        )}
      </span>
    ),
  },
]

export const TERM_COLUMNS: Column<LayerTerm>[] = [
  {
    id: 'term',
    header: 'Term',
    cell: (t) => <NameCell name={t.term} text={t.definition_text} />,
  },
  { id: 'defined_in', header: 'Defined in', cell: (t) => t.defined_in_label },
  { id: 'source', header: 'Source', cell: (t) => <SourceBadge source={t.source} /> },
]

function Code({ children }: { children: string }) {
  return <code className="tw:whitespace-pre-wrap tw:break-words">{children}</code>
}

const listed = (values: string[]) => values.join(', ')

export function MetricDetail({ metric }: { metric: LayerMetric }) {
  const facts: Fact[] = [{ label: 'Type', value: metric.type || '—' }]
  if (metric.unit) facts.push({ label: 'Unit', value: metric.unit })
  if (metric.grain) facts.push({ label: 'Grain', value: metric.grain })
  if (metric.tables.length > 0) facts.push({ label: 'Tables', value: listed(metric.tables) })
  else if (metric.table_name) facts.push({ label: 'Table', value: metric.table_name })
  if (metric.dimensions.length > 0)
    facts.push({ label: 'Dimensions', value: listed(metric.dimensions) })
  if (metric.synonyms.length > 0) facts.push({ label: 'Synonyms', value: listed(metric.synonyms) })
  if (metric.time_column) facts.push({ label: 'Time column', value: metric.time_column })
  if (metric.expression)
    facts.push({ label: 'Expression', value: <Code>{metric.expression}</Code> })
  if (metric.sql) facts.push({ label: 'SQL', value: <Code>{metric.sql}</Code> })
  for (const [dialect, sql] of Object.entries(metric.sql_variants))
    facts.push({
      label: `Variant: ${dialect}`,
      key: `variant-${dialect}`,
      value: <Code>{sql}</Code>,
    })
  if (metric.filters.length > 0) facts.push({ label: 'Filters', value: listed(metric.filters) })
  if (metric.notes.length > 0) facts.push({ label: 'Notes', value: listed(metric.notes) })
  if (metric.validation) facts.push({ label: 'Validation', value: metric.validation, tone: 'warn' })
  return (
    <>
      {metric.description_markdown ? (
        <ProseBlock source={metric.description_markdown} />
      ) : (
        metric.description_text && <p>{metric.description_text}</p>
      )}
      <FactList facts={facts} />
      {metric.model_href && <AppLink href={metric.model_href}>Open in the model →</AppLink>}
      {metric.catalog_href && <AppLink href={metric.catalog_href}>Review approval</AppLink>}
    </>
  )
}

export function TermDetail({ term, onTerm }: { term: LayerTerm; onTerm: (label: string) => void }) {
  const facts: Fact[] = [{ label: 'Defined in', value: term.defined_in_label }]
  if (term.see_also.length > 0)
    facts.push({
      label: 'See also',
      value: (
        <span className="tw:flex tw:flex-wrap tw:gap-2">
          {term.see_also.map((ref) =>
            ref.kind === 'term' ? (
              <Button
                key={ref.label}
                type="button"
                variant="inline"
                size="small"
                onClick={() => onTerm(ref.label)}
              >
                {ref.label}
              </Button>
            ) : ref.kind === 'metric' ? (
              <AppLink
                key={ref.label}
                href={`/semantic-layer?tab=all_metrics&q=${encodeURIComponent(ref.label)}`}
              >
                {ref.label}
              </AppLink>
            ) : (
              <span key={ref.label} title="No definition with this name">
                {ref.label}
              </span>
            ),
          )}
        </span>
      ),
    })
  return (
    <>
      <ProseBlock source={term.definition} />
      <FactList facts={facts} />
    </>
  )
}

export function ModelsEmpty({ isAdmin, canAuthor }: { isAdmin: boolean; canAuthor: boolean }) {
  const action = isAdmin ? (
    <Button asChild variant="primary">
      <AppLink href="/admin/semantic-sources">Add a semantic source</AppLink>
    </Button>
  ) : canAuthor ? (
    <Button asChild variant="primary">
      <AppLink href="/semantic-layer/new">Author a model</AppLink>
    </Button>
  ) : undefined
  const body = isAdmin
    ? 'Import a semantic model from a source, or author one by hand.'
    : canAuthor
      ? 'Author one and an admin will review it, or ask for access to an existing model.'
      : 'Ask an admin to import or author one, or to grant you access to an existing one.'
  return (
    <StateView
      state="empty"
      size="page"
      title="No semantic model yet"
      message={body}
      action={action}
      hint={
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {isAdmin && (
            <>
              Or <AppLink href="/semantic-layer/new">author a model by hand</AppLink>.{' '}
            </>
          )}
          The <AppLink href="/semantic-layer?tab=all_metrics">Metrics</AppLink> tab lists every
          metric registered here.
        </p>
      }
    />
  )
}

export function MetricsEmpty({ hasModels }: { hasModels: boolean }) {
  return (
    <StateView
      state="empty"
      message={
        hasModels ? (
          <>
            No metrics registered yet — but this instance has a semantic model.{' '}
            <AppLink href="/semantic-layer">Models — its datasets and relationships →</AppLink>{' '}
            Metrics are a separate projection; import a starter pack with{' '}
            <code>agnes admin metrics import docs/metrics/</code>
          </>
        ) : (
          <>
            No metrics registered yet. Import a starter pack with{' '}
            <code>agnes admin metrics import docs/metrics/</code>
          </>
        )
      }
    />
  )
}

export function TermsEmpty() {
  return <StateView state="empty" message="No glossary terms yet." />
}

export const TAB_LABELS: Record<LayerTab, string> = {
  models: 'Semantic models',
  all_metrics: 'All metrics',
  all_glossary: 'All glossary',
}

const NEXT_TAB_LABELS: Record<LayerTab, string> = { ...TAB_LABELS, all_glossary: 'All terms' }

export function useTabLabels(): Record<LayerTab, string> {
  return useLookNext() ? NEXT_TAB_LABELS : TAB_LABELS
}

export interface OtherTab {
  tab: LayerTab
  count: number
}

export function nothingFoundMessage(
  others: OtherTab[],
  labels: Record<LayerTab, string> = TAB_LABELS,
): string {
  if (others.length === 0) return 'Nothing matches that search.'
  return `Nothing here matches — but ${others
    .map((o) => `${o.count} in ${labels[o.tab]}`)
    .join(' and ')}.`
}

export function JumpButtons({
  others,
  onJump,
  labels = TAB_LABELS,
}: {
  others: OtherTab[]
  onJump: (tab: LayerTab) => void
  labels?: Record<LayerTab, string>
}) {
  return others.map((o) => (
    <Button
      key={o.tab}
      type="button"
      variant="secondary"
      size="small"
      onClick={() => onJump(o.tab)}
    >
      Show {labels[o.tab]}
    </Button>
  ))
}
