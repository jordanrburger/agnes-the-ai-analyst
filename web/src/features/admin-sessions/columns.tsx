import { AppLink } from '../../patterns/AppLink'
import { Badge, ButtonInline } from '@keboola/design'
import {
  TitleCell,
  formatTimestamp,
  type Column,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { sessionHref, type SessionFacets, type SessionRow, type SessionsFilters } from './api'
import {
  costTitle,
  fmtCost,
  fmtDuration,
  fmtN,
  fmtTokens,
  tokensTitle,
  toolCallsTitle,
} from './format'
import { StatusMark } from '../../patterns/StatusMark'
import { formatNumber } from '../../patterns/numberFormat'

export const QUICK_VIEWS = [
  { id: 'all', label: 'All', patch: { only_errors: false, sort: 'started_at:desc' } },
  { id: 'errors', label: 'With errors', patch: { only_errors: true, sort: 'tool_errors:desc' } },
  { id: 'slowest', label: 'Slowest', patch: { only_errors: false, sort: 'active_seconds:desc' } },
  { id: 'tokens', label: 'Most tokens', patch: { only_errors: false, sort: 'total_tokens:desc' } },
] as const satisfies readonly { id: string; label: string; patch: Partial<SessionsFilters> }[]

export const ORDERINGS = [
  { value: 'started_at:desc', label: 'Newest first' },
  { value: 'started_at:asc', label: 'Oldest first' },
  { value: 'active_seconds:desc', label: 'Longest active' },
  { value: 'tool_calls:desc', label: 'Most tool calls' },
  { value: 'tool_errors:desc', label: 'Most errors' },
  { value: 'total_tokens:desc', label: 'Most tokens' },
]

export function quickViewOf(f: SessionsFilters): string | null {
  const hit = QUICK_VIEWS.find(
    (v) => v.patch.only_errors === f.only_errors && v.patch.sort === f.sort,
  )
  return hit?.id ?? null
}

const HELD_LABELS: Record<string, string> = {
  restricted: 'Restricted',
  not_saved: 'Not saved',
  pending: 'Not checked yet',
}

const SINGLE_KEYS = ['username', 'model', 'source', 'outcome', 'review', 'tag', 'rating'] as const
export const OUTCOME_KEYS = ['outcome'] as const
export const ANNOTATION_KEYS = ['review', 'tag', 'rating'] as const
export type FacetKey = (typeof SINGLE_KEYS)[number] | 'only_errors'

export function selectionOf(f: SessionsFilters): FacetSelection {
  const sel: Record<string, string[]> = {}
  for (const key of SINGLE_KEYS) if (f[key]) sel[key] = [f[key]]
  if (f.only_errors) sel.only_errors = ['errors only']
  return sel
}

export function filtersFromSelection(sel: FacetSelection): Partial<SessionsFilters> {
  const patch: Partial<SessionsFilters> = {}
  for (const key of SINGLE_KEYS) patch[key] = sel[key]?.at(-1) ?? ''
  patch.only_errors = (sel.only_errors?.length ?? 0) > 0
  return patch
}

function echo(sel: FacetSelection, key: string): string[] {
  return [...(sel[key] ?? [])]
}

export function sessionFacets(
  facets: SessionFacets | undefined,
  sel: FacetSelection,
  outcomesAvailable: boolean,
  annotationsAvailable: boolean,
): Facet<SessionRow>[] {
  const list: Facet<SessionRow>[] = [
    {
      key: 'username',
      label: 'User',
      single: true,
      options: facets?.users.flatMap((u) => (u.value ? [u.value] : [])) ?? [],
      values: () => echo(sel, 'username'),
    },
    {
      key: 'model',
      label: 'Model',
      single: true,
      options: facets?.models.flatMap((m) => (m.value ? [m.value] : [])) ?? [],
      values: () => echo(sel, 'model'),
    },
    {
      key: 'source',
      label: 'Surface',
      single: true,
      options: facets?.sources.flatMap((s) => (s.value ? [s.value] : [])) ?? [],
      values: () => echo(sel, 'source'),
    },
  ]
  if (outcomesAvailable)
    list.push({
      key: 'outcome',
      label: 'Outcome',
      single: true,
      options: ['succeeded', 'failed', 'unknown'],
      values: () => echo(sel, 'outcome'),
    })
  if (annotationsAvailable) {
    list.push(
      {
        key: 'review',
        label: 'Review',
        single: true,
        options: ['needs_review', 'reviewed', 'unreviewed'],
        values: () => echo(sel, 'review'),
      },
      {
        key: 'tag',
        label: 'Tag',
        single: true,
        options: facets?.tags.map((t) => t.tag) ?? [],
        values: () => echo(sel, 'tag'),
      },
      {
        key: 'rating',
        label: 'Rating',
        single: true,
        options: ['good', 'bad'],
        values: () => echo(sel, 'rating'),
      },
    )
  }
  list.push({
    key: 'only_errors',
    label: 'Errors',
    options: ['errors only'],
    values: () => echo(sel, 'only_errors'),
  })
  return list
}

function fileStem(row: SessionRow): string {
  return (
    (row.session_file ?? '')
      .split('/')
      .pop()
      ?.replace(/\.jsonl$/, '') ?? ''
  )
}

function matchText(row: SessionRow): string | null {
  if (!row.match) return null
  return `matched in ${row.match}${row.snippet ? `: ${row.snippet}` : ''}${row.match_role ? ` (${row.match_role})` : ''}`
}

function WhenCell({ row }: { row: SessionRow }) {
  const stem = fileStem(row)
  const resumed = row.session_id && stem && row.session_id !== stem
  return (
    <TitleCell
      href={sessionHref(row)}
      title={formatTimestamp(row.started_at) || '—'}
      description={matchText(row)}
      badge={
        resumed ? (
          <Badge
            variant="pill"
            color="gray-inverse"
            title="Resumed/forked session: the transcript file id differs from the content session id. Audit session.upload rows reference the FILE id."
          >
            file: {stem.slice(0, 8)}…
          </Badge>
        ) : undefined
      }
    />
  )
}

function outcomeTitle(o: NonNullable<SessionRow['outcome']>): string {
  const bits: string[] = []
  if (o.label) bits.push(o.label)
  if (o.category) bits.push(`category: ${o.category}`)
  if (o.confidence != null)
    bits.push(`confidence: ${formatNumber(o.confidence, { digits: 2, fixed: true })}`)
  if (o.decided_by) bits.push(`decided by: ${o.decided_by}`)
  bits.push(`corpus: ${o.source ?? '—'}`)
  return `${bits.join(' · ')} — open the full analysis`
}

function OutcomeCell({ row }: { row: SessionRow }) {
  const o = row.outcome
  if (!o) return <span title="No session-analysis verdict for this conversation yet.">—</span>
  const text = o.succeeded ? 'Succeeded' : o.failure_type ? `Failed · ${o.failure_type}` : 'Failed'
  const href = `/admin/session-analysis?thread=${encodeURIComponent(row.session_id ?? '')}&source=${encodeURIComponent(o.source ?? '')}`
  return (
    <AppLink href={href} title={outcomeTitle(o)}>
      <StatusMark tone={o.succeeded ? 'found' : 'failed'} label={text} />
    </AppLink>
  )
}

function ReviewCell({ row, onAnnotate }: { row: SessionRow; onAnnotate: (r: SessionRow) => void }) {
  const a = row.annotation
  const title = a?.updated_at
    ? `Last changed by ${a.updated_by_email ?? 'someone'} ${formatTimestamp(a.updated_at)}`
    : 'Nobody has annotated this session'
  const parts: string[] = []
  if (a?.rating) parts.push(a.rating)
  if (a?.tags.length) parts.push(a.tags.join(', '))
  if (a?.note) parts.push('note')
  return (
    <span title={title}>
      {a?.review_state === 'reviewed' && <StatusMark tone="ready" label="Reviewed" />}
      {a?.review_state === 'needs_review' && (
        <StatusMark tone="needs-you" label="Needs review" />
      )}{' '}
      <ButtonInline color="link" onClick={() => onAnnotate(row)}>
        {parts.length ? parts.join(' · ') : 'annotate'}
      </ButtonInline>
    </span>
  )
}

export function sessionColumns(opts: {
  outcomesAvailable: boolean
  annotationsAvailable: boolean
  onAnnotate: (r: SessionRow) => void
}): Column<SessionRow>[] {
  const cols: Column<SessionRow>[] = [
    { id: 'when', header: 'When', cell: (r) => <WhenCell row={r} /> },
    {
      id: 'user',
      header: 'User',
      cell: (r) => r.username || (r.session_dir === '_' ? 'Unassigned' : r.session_dir || '—'),
    },
    {
      id: 'source',
      header: 'Source',
      cell: (r) => (
        <>
          {r.source ?? '—'}
          {r.identity && r.identity !== 'verified' && (
            <>
              {' '}
              <Badge variant="pill" color="amber-inverse">
                {r.identity}
              </Badge>
            </>
          )}
          {r.sensitivity && (
            <>
              {' '}
              <Badge variant="pill" color="orange-inverse">
                {HELD_LABELS[r.sensitivity] ?? 'Held back'}
              </Badge>
            </>
          )}
        </>
      ),
    },
    { id: 'active', header: 'Active', cell: (r) => fmtDuration(r.active_seconds) },
    {
      id: 'tools',
      header: 'Tool calls',
      cell: (r) => (
        <span title={toolCallsTitle(r)}>{fmtN(r.tool_calls_total ?? r.tool_calls)}</span>
      ),
    },
    {
      id: 'errors',
      header: 'Errors',
      cell: (r) => (r.tool_errors ? <StatusMark tone="failed" label={fmtN(r.tool_errors)} /> : '0'),
    },
  ]
  if (opts.outcomesAvailable)
    cols.push({ id: 'outcome', header: 'Outcome', cell: (r) => <OutcomeCell row={r} /> })
  if (opts.annotationsAvailable)
    cols.push({
      id: 'review',
      header: 'Review',
      cell: (r) => <ReviewCell row={r} onAnnotate={opts.onAnnotate} />,
    })
  cols.push(
    {
      id: 'tokens',
      header: 'Tokens',
      cell: (r) => <span title={tokensTitle(r)}>{fmtTokens(r.total_tokens)}</span>,
    },
    {
      id: 'cost',
      header: 'Cost',
      headTitle: "Priced on each session's own model.",
      cell: (r) => (
        <span title={costTitle(r)}>
          {r.cost_usd != null && r.priced_as == null ? '~' : ''}
          {fmtCost(r.cost_usd)}
        </span>
      ),
    },
    { id: 'model', header: 'Model', cell: (r) => r.primary_model ?? '—' },
  )
  return cols
}
