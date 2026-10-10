import { Badge, Button, Select, type SelectItem } from '@keboola/design'
import type { ReactNode } from 'react'
import { FactList, IndexCardLink, StateView, type Column, type Fact } from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import type { LayerModel, LayerSort, LayerTab, LayerTerm } from './types'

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
        aria-label="Sort definitions"
        sizing="medium"
        items={SORT_ITEMS}
        value={value}
        onValueChange={(next) => onChange(next === 'name_desc' ? 'name_desc' : 'name_asc')}
      />
    </div>
  )
}

export function NewModelAction() {
  return (
    <Button asChild variant="outline" size="small">
      <a href="/semantic-layer/new">New model</a>
    </Button>
  )
}

const plural = (n: number, noun: string) => `${n} ${noun}${n === 1 ? '' : 's'}`

function modelCounts(m: LayerModel): string {
  const c = m.counts
  return [
    c.datasets ? plural(c.datasets, 'dataset') : null,
    c.metrics ? plural(c.metrics, 'metric') : null,
    c.constraints ? plural(c.constraints, 'constraint') : null,
    c.relationships ? plural(c.relationships, 'relationship') : null,
    c.glossary ? plural(c.glossary, 'glossary term') : null,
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
        {invalid && (
          <Badge variant="pill" color="red">
            Invalid
          </Badge>
        )}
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

export const TERM_COLUMNS: Column<LayerTerm>[] = [
  {
    id: 'term',
    header: 'Term',
    cell: (t) => <NameCell name={t.term} text={t.definition_text} />,
  },
  { id: 'defined_in', header: 'Defined in', cell: (t) => t.defined_in_label },
  { id: 'source', header: 'Source', cell: (t) => <SourceBadge source={t.source} /> },
]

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
              <a
                key={ref.label}
                href={`/semantic-layer?tab=all_metrics&q=${encodeURIComponent(ref.label)}`}
              >
                {ref.label}
              </a>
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
      <a href="/admin/semantic-sources">Add a semantic source</a>
    </Button>
  ) : canAuthor ? (
    <Button asChild variant="primary">
      <a href="/semantic-layer/new">Author a model</a>
    </Button>
  ) : undefined
  const body = isAdmin
    ? 'Import a semantic model from a source, or author one by hand.'
    : canAuthor
      ? 'Author one and an admin will review it, or ask for access to an existing model.'
      : 'Ask an admin to import or author one, or to grant you access to an existing one.'
  return (
    <>
      <StateView
        state="empty"
        message={
          <>
            <strong>No semantic model available</strong> {body}
          </>
        }
        action={action}
      />
      {isAdmin && (
        <p>
          Or <a href="/semantic-layer/new">author a model by hand</a> — datasets, metrics and the
          context an agent needs to read them.
        </p>
      )}
      <p>
        The <a href="/semantic-layer?tab=all_metrics">Metrics</a> tab lists every metric registered
        here, document-backed or not.
      </p>
    </>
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

export function NothingFound({
  others,
  onJump,
}: {
  others: { tab: LayerTab; count: number }[]
  onJump: (tab: LayerTab) => void
}) {
  if (others.length === 0)
    return <StateView state="nothing_found" message="Nothing matches that search." />
  return (
    <StateView
      state="nothing_found"
      message={`Nothing here matches — but ${others
        .map((o) => `${o.count} in ${TAB_LABELS[o.tab]}`)
        .join(' and ')}.`}
      action={others.map((o) => (
        <Button
          key={o.tab}
          type="button"
          variant="outline"
          size="small"
          onClick={() => onJump(o.tab)}
        >
          Show {TAB_LABELS[o.tab]}
        </Button>
      ))}
    />
  )
}
