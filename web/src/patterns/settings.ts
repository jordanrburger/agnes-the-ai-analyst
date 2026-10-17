import { formatSize } from './fileSize'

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

export type SettingSource = 'default' | 'changed' | 'config_file' | 'env'

export type SettingEffect = 'live' | 'restart' | 'deploy'

export interface SettingOption {
  value: string
  label: string
}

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

export function toDisplay(value: SettingValue, scale?: number | null): SettingValue {
  if (!scale || typeof value !== 'number') return value
  return Number((value / scale).toFixed(3))
}

export function fromDisplay(value: number, scale?: number | null): number {
  return scale ? Math.round(value * scale) : value
}

export interface Displayable {
  kind: SettingKind
  options?: SettingOption[]
  unit?: string | null
  displayScale?: number | null
}

const EMBEDDED_FILE_MIN_LENGTH = 120

function afterToken(text: string, token: string, from: number): number {
  const at = text.indexOf(token, from)
  return at < 0 ? -1 : at + token.length
}

function declarationEnd(text: string, pos: number): number {
  const close = text.indexOf('>', pos)
  const bracket = text.indexOf('[', pos)
  if (bracket >= 0 && (close < 0 || bracket < close)) {
    const bracketEnd = text.indexOf(']', bracket)
    return bracketEnd < 0 ? -1 : afterToken(text, '>', bracketEnd)
  }
  return close < 0 ? -1 : close + 1
}

function firstElementStart(text: string): number {
  let pos = 0
  for (;;) {
    while (pos < text.length && text.charAt(pos).trim() === '') pos += 1
    let next: number
    if (text.startsWith('<!--', pos)) next = afterToken(text, '-->', pos + 4)
    else if (text.startsWith('<?', pos)) next = afterToken(text, '?>', pos + 2)
    else if (text.startsWith('<!', pos)) next = declarationEnd(text, pos)
    else return pos
    if (next < 0) return -1
    pos = next
  }
}

function withoutTrailingDeclarations(text: string): string {
  let rest = text.trimEnd()
  for (;;) {
    const open = rest.endsWith('-->')
      ? rest.lastIndexOf('<!--')
      : rest.endsWith('?>')
        ? rest.lastIndexOf('<?')
        : -1
    if (open < 0) return rest
    rest = rest.slice(0, open).trimEnd()
  }
}

function embeddedFileKind(value: string): string | null {
  const text = value.trim().toLowerCase()
  if (text.startsWith('data:image/')) return 'embedded image'
  const start = firstElementStart(text)
  if (start < 0) return null
  const body = withoutTrailingDeclarations(text)
  if (text.startsWith('<svg', start) && (body.endsWith('</svg>') || body.endsWith('/>'))) {
    return 'SVG'
  }
  const singleTag = body.indexOf('<', start + 1) < 0
  if (text.startsWith('<img', start) && singleTag && text.includes('data:image/')) {
    return 'embedded image'
  }
  return null
}

function embeddedFileLabel(value: string): string | null {
  if (value.length <= EMBEDDED_FILE_MIN_LENGTH) return null
  const kind = embeddedFileKind(value)
  return kind ? `${kind}, ${formatSize(new TextEncoder().encode(value).length)}` : null
}

export function formatValue(item: Displayable, value: SettingValue | undefined): string {
  if (value === undefined || value === null || value === '') return 'empty'
  if (item.kind === 'select') {
    return item.options?.find((o) => o.value === String(value))?.label ?? String(value)
  }
  if (typeof value === 'boolean') return value ? 'on' : 'off'
  if (Array.isArray(value)) return value.length ? value.join(', ') : 'empty list'
  if (typeof value === 'object') return JSON.stringify(value)
  const embedded = typeof value === 'string' ? embeddedFileLabel(value) : null
  if (embedded) return embedded
  const shown = toDisplay(value, item.displayScale)
  return typeof shown === 'number' && item.unit ? `${shown} ${item.unit}` : String(shown)
}

export function currentValue(draft: Draft, key: string, inForce: SettingValue): SettingValue {
  const entry = draft[key]
  return entry ? entry.value : inForce
}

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

export function secretEdited(entry: DraftEntry | undefined): boolean {
  return !!entry && (entry.reset || (typeof entry.value === 'string' && entry.value.length > 0))
}
