import { pluralWord } from './pluralize'
/** Faceted filtering for an IndexSection — the semantics of the legacy
    `app/web/static/js/filter_toolbar.js`, as pure functions: AND across
    facets, OR within one, and a `multi` facet reads its row value as a set.
    The wording helpers copy that file's strings so a flipped page's count
    and chips read exactly as its `/_legacy` twin's. */

/** One multi-select category of the Filter menu — deliberately only the
    basic mode of `filter_toolbar.js`. Its exclusive (radio), default-selection,
    search-spanning and toggle modes are not modelled; a page that needs one
    adds it here as a pattern change, rather than working around this type. */
export interface Facet<T> {
  key: string
  label: string
  /** The row's value(s) for this facet. An empty array means "no value". */
  values: (row: T) => string[]
  /** Informational: the row carries a set. Matching is the same either way. */
  multi?: boolean
  order?: readonly string[]
  options?: readonly string[]
  counts?: Readonly<Record<string, number>>
  countsCover?: boolean
  single?: boolean
  toggle?: boolean
  description?: string
  match?: FacetMatch
  onMatchChange?: (match: FacetMatch) => void
  matchLabel?: string
  display?: (value: string) => string
  valueInTitle?: boolean
}

export type FacetMatch = 'any' | 'all'

export type FacetSelection = Readonly<Record<string, readonly string[]>>

const CHIP_MAX_VALUES = 3

/**
 * A facet's options: every value its rows carry, plus `keep` — the values
 * already selected — so a selection that outlived its rows (the query
 * refreshed) stays in the menu, where it can be unticked.
 */
export function facetOptions<T>(
  rows: T[],
  facet: Facet<T>,
  keep: readonly string[] = [],
): string[] {
  const seen = new Set<string>([
    ...(facet.options ?? []),
    ...Object.keys(facet.counts ?? {}).filter((value) => value !== ''),
    ...keep,
  ])
  for (const row of rows) for (const v of facet.values(row)) if (v !== '') seen.add(v)
  const rank = (v: string) => {
    const i = facet.order?.indexOf(v) ?? -1
    return i === -1 ? Number.MAX_SAFE_INTEGER : i
  }
  const shown = facet.display ?? ((v: string) => v)
  return [...seen].sort((a, b) => rank(a) - rank(b) || shown(a).localeCompare(shown(b)))
}

export function facetDisplay<T>(
  facet: Facet<T>,
  among: readonly string[],
): (value: string) => string {
  const text = facet.display
  if (!text) return (v) => v
  if (facet.valueInTitle) return text
  const uses = new Map<string, number>()
  for (const v of new Set(among)) uses.set(text(v), (uses.get(text(v)) ?? 0) + 1)
  return (v) => {
    const t = text(v)
    return t !== v && (uses.get(t) ?? 0) > 1 ? `${t} (${v})` : t
  }
}

export function facetCounts<T>(rows: T[], facet: Facet<T>): Map<string, number> {
  const counts = new Map<string, number>()
  for (const row of rows)
    for (const v of new Set(facet.values(row))) counts.set(v, (counts.get(v) ?? 0) + 1)
  return counts
}

export function applyFacets<T>(rows: T[], facets: Facet<T>[], sel: FacetSelection): T[] {
  const active = facets.filter((f) => (sel[f.key]?.length ?? 0) > 0)
  if (active.length === 0) return rows
  return rows.filter((row) =>
    active.every((f) => {
      const wanted = sel[f.key]!
      const have = f.values(row)
      return f.match === 'all'
        ? wanted.every((v) => have.includes(v))
        : have.some((v) => wanted.includes(v))
    }),
  )
}

export interface RelaxSuggestion {
  facetKey: string
  label: string
  selection: FacetSelection
  total: number
}

function bestRelax<T>(
  facets: Facet<T>[],
  selection: FacetSelection,
  total: (facet: Facet<T>, rest: FacetSelection) => number | undefined,
): RelaxSuggestion | undefined {
  return facets
    .filter((f) => (selection[f.key]?.length ?? 0) > 0)
    .map((f) => {
      const rest = { ...selection }
      delete rest[f.key]
      return {
        facetKey: f.key,
        label: `“${f.label}: ${(selection[f.key] ?? []).map(f.display ?? ((v) => v)).join(', ')}”`,
        selection: rest,
        total: total(f, rest) ?? 0,
      }
    })
    .filter((c) => c.total > 0)
    .sort((x, y) => y.total - x.total)[0]
}

export function relaxSuggestion<T>(
  rows: T[],
  facets: Facet<T>[],
  selection: FacetSelection,
  skip?: (facet: Facet<T>) => boolean,
): RelaxSuggestion | undefined {
  return bestRelax(facets, selection, (f, rest) =>
    skip?.(f) ? undefined : applyFacets(rows, facets, rest).length,
  )
}

export function countedRelaxSuggestion<T>(
  facets: Facet<T>[],
  selection: FacetSelection,
  skip?: (facet: Facet<T>) => boolean,
): RelaxSuggestion | undefined {
  return bestRelax(facets, selection, (f) =>
    f.countsCover && f.counts && !skip?.(f)
      ? Object.values(f.counts).reduce((n, c) => n + c, 0)
      : undefined,
  )
}

export function appliedCount(sel: FacetSelection): number {
  return Object.values(sel).reduce((n, vs) => n + vs.length, 0)
}

export function chipLabel(
  facet: Pick<Facet<unknown>, 'label' | 'match' | 'onMatchChange'>,
  count: number,
): string {
  if (!facet.onMatchChange || count < 2) return facet.label
  return `${facet.label}, ${facet.match === 'all' ? 'all' : 'any'} of`
}

export function chipValues(values: readonly string[]): string {
  if (values.length <= CHIP_MAX_VALUES) return values.join(', ')
  return `${values.slice(0, CHIP_MAX_VALUES).join(', ')} +${values.length - CHIP_MAX_VALUES}`
}

export function countText(visible: number, total: number, noun: string, plural?: string): string {
  const word = pluralWord(total, noun, plural)
  return visible === total ? `${total} ${word}` : `${visible} of ${total} ${word}`
}

/** One option of an `ExclusiveFacet`. */
export type ExclusiveFacetOptionTone = 'success' | 'warn' | 'danger' | 'muted'

export interface ExclusiveFacetOption {
  value: string
  label: string
  count?: number
  disabled?: boolean
  tone?: ExclusiveFacetOptionTone
}

/**
 * A single-choice facet — `Facet<T>`'s "exclusive (radio)" mode, named in
 * this file's own header comment as not yet modelled. Unlike `Facet<T>`,
 * whose options are read off already-loaded `rows`, an exclusive facet's
 * options are fixed and independent of what is currently loaded: the pilot
 * consumer (`/admin/studio/suggestions`) re-fetches its rows FROM the
 * server keyed on the selected option (`?status=`), so at any moment the
 * loaded rows carry only the SELECTED option's value — deriving options
 * from rows would leave the other two options with nothing to show.
 * `defaultValue` must name one of `options`; the component that renders
 * this facet never lets the selection resolve to anything else, including
 * "none" — see `ExclusiveFacetFilter` in `FacetFilter.tsx`.
 */
export interface ExclusiveFacet {
  key: string
  label: string
  options: readonly ExclusiveFacetOption[]
  defaultValue: string
}
