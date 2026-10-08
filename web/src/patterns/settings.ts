// Pure helpers behind SettingsOverview and SettingsArea: search ranking, value display and the draft diff.
// Kept out of the component so they're tested without rendering.

export type SettingKind =
  | 'text'
  | 'integer'
  | 'number'
  | 'toggle'
  | 'select'
  | 'list'
  | 'map'
  | 'json'
  | 'secret'
  | 'readonly'

export type SettingValue = string | number | boolean | null | string[] | { [key: string]: unknown }

/** Where the value in force comes from. */
export type SettingSource = 'default' | 'changed' | 'config_file' | 'env'

/** What saving this setting does. */
export type SettingEffect = 'live' | 'restart' | 'deploy'

export interface SettingOption {
  value: string
  label: string
}

/** A pending edit. `reset` sends "unset" so the setting falls back to its default. */
export interface DraftEntry {
  value: SettingValue
  reset?: boolean
}

export type Draft = Record<string, DraftEntry>

const SYNONYM_PATTERN = /[^a-z0-9]+/

export function words(text: string | undefined | null): string[] {
  return String(text ?? '')
    .toLowerCase()
    .split(SYNONYM_PATTERN)
    .filter(Boolean)
}

export interface SearchTerm {
  term: string
  /** Synonyms only match whole words ("sso" finds "Sign-in", not "Signals"). */
  exact: boolean
}

export function searchTerms(
  query: string,
  synonyms: Record<string, string[]> = {},
): SearchTerm[][] {
  return words(query).map((w) => [
    { term: w, exact: false },
    ...(synonyms[w] ?? []).map((term) => ({ term, exact: true })),
  ])
}

export function matchesWord(text: string | undefined | null, t: SearchTerm): boolean {
  return words(text).some((w) => (t.exact ? w === t.term : w.startsWith(t.term)))
}

export interface Searchable {
  label: string
  group: string
  key: string
  help?: string
  tier: 'basic' | 'advanced'
  demoted?: boolean
}

/**
 * Score one setting against the query. Per term: whole-word label match 5, label prefix 4,
 * group 3, key 2, help text 1; 0 if any term misses. Basic settings and names that start
 * with the first term rank a little higher, settings that can't be edited a little lower.
 * A score of `WEAK` or less means only the help text mentioned it.
 */
export const WEAK = 1.2

export function scoreSetting(item: Searchable, terms: SearchTerm[][]): number {
  if (!terms.length) return 2
  let total = 0
  for (const alternatives of terms) {
    let best = 0
    for (const t of alternatives) {
      if (!t.exact && words(item.label).includes(t.term)) best = Math.max(best, 5)
      else if (matchesWord(item.label, t)) best = Math.max(best, 4)
      else if (matchesWord(item.group, t)) best = Math.max(best, 3)
      else if (matchesWord(item.key, t)) best = Math.max(best, 2)
      else if (matchesWord(item.help, t)) best = Math.max(best, 1)
    }
    if (!best) return 0
    total += best
  }
  const first = words(item.label)[0]
  const firstTerms = terms[0] ?? []
  const lead = first && firstTerms.some((t) => !t.exact && first.startsWith(t.term)) ? 0.4 : 0
  return total / terms.length + lead + (item.tier === 'basic' ? 0.2 : 0) - (item.demoted ? 0.5 : 0)
}

/**
 * Fallback ranking when nothing matches every word: each word adds what it would score on its
 * own, so a setting hitting both words weakly can still outrank one hitting a single word.
 */
export function partialHits(item: Searchable, terms: SearchTerm[][]): number {
  return terms.reduce((sum, alts) => sum + Math.max(0, scoreSetting(item, [alts])), 0)
}

export function isEmptyValue(v: SettingValue | undefined): boolean {
  return (
    v === null ||
    v === undefined ||
    v === '' ||
    (Array.isArray(v) && v.length === 0) ||
    (typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === 0)
  )
}

export function sameValue(a: SettingValue | undefined, b: SettingValue | undefined): boolean {
  if (isEmptyValue(a) && isEmptyValue(b)) return true
  return JSON.stringify(a) === JSON.stringify(b)
}

/** Stored value → the number people type (bytes → GiB). */
export function toDisplay(value: SettingValue, scale?: number | null): SettingValue {
  if (!scale || typeof value !== 'number') return value
  return Number((value / scale).toFixed(3))
}

/** Typed number → the stored value (GiB → bytes). */
export function fromDisplay(value: number, scale?: number | null): number {
  return scale ? Math.round(value * scale) : value
}

export interface Displayable {
  kind: SettingKind
  options?: SettingOption[]
  unit?: string | null
  displayScale?: number | null
}

export function formatValue(item: Displayable, value: SettingValue | undefined): string {
  if (value === undefined || value === null || value === '') return 'empty'
  if (item.kind === 'select') {
    return item.options?.find((o) => o.value === String(value))?.label ?? String(value)
  }
  if (typeof value === 'boolean') return value ? 'on' : 'off'
  if (Array.isArray(value)) return value.length ? value.join(', ') : 'empty list'
  if (typeof value === 'object') return JSON.stringify(value)
  const shown = toDisplay(value, item.displayScale)
  return typeof shown === 'number' && item.unit ? `${shown} ${item.unit}` : String(shown)
}

/** The value a setting shows: the pending edit, else what's in force. */
export function currentValue(draft: Draft, key: string, inForce: SettingValue): SettingValue {
  const entry = draft[key]
  // A reset carries the value it goes back to (the default, or the config file's value).
  return entry ? entry.value : inForce
}

/**
 * Apply one edit to the draft. An edit back to what's in force drops the entry,
 * so "unsaved" always means "would change something".
 */
export function withEdit(
  draft: Draft,
  key: string,
  next: DraftEntry,
  inForce: SettingValue,
): Draft {
  const rest = { ...draft }
  delete rest[key]
  if (!next.reset && sameValue(next.value, inForce)) return rest
  return { ...rest, [key]: next }
}

/** A secret's draft is the typed text; it is unchanged while nothing was typed. */
export function secretEdited(entry: DraftEntry | undefined): boolean {
  return !!entry && (entry.reset || (typeof entry.value === 'string' && entry.value.length > 0))
}
