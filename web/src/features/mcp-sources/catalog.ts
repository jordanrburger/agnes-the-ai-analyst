import type { CatalogEntry } from './types'

export type CatalogSort = 'name' | 'category'

export const SORT_LABELS: Record<CatalogSort, string> = {
  name: 'Name A–Z',
  category: 'Category',
}

export const ALL_CATEGORIES = 'all'

export function toIdentifier(raw: string): string {
  const cleaned = raw
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
  if (!cleaned) return ''
  const safe = /^[0-9]/.test(cleaned) ? `mcp_${cleaned}` : cleaned
  return safe.slice(0, 64)
}

export function catalogSourceName(entry: CatalogEntry): string {
  return toIdentifier(entry.slug) || toIdentifier(entry.name) || 'mcp_source'
}

export function alternativeName(name: string): string {
  return `${name}_2`.slice(0, 64)
}

export function categoriesOf(entries: readonly CatalogEntry[]): string[] {
  return [...new Set(entries.map((e) => e.category))].sort((a, b) => a.localeCompare(b))
}

export function matchesCatalogSearch(entry: CatalogEntry, term: string): boolean {
  const q = term.trim().toLowerCase()
  if (!q) return true
  return (
    entry.name.toLowerCase().includes(q) ||
    entry.description.toLowerCase().includes(q) ||
    entry.category.toLowerCase().includes(q) ||
    entry.slug.toLowerCase().includes(q)
  )
}

export function visibleCatalog(
  entries: readonly CatalogEntry[],
  term: string,
  category: string,
  sort: CatalogSort,
): CatalogEntry[] {
  const kept = entries.filter(
    (e) =>
      (category === ALL_CATEGORIES || e.category === category) && matchesCatalogSearch(e, term),
  )
  const byName = (a: CatalogEntry, b: CatalogEntry) => a.name.localeCompare(b.name)
  return kept.sort(
    sort === 'category' ? (a, b) => a.category.localeCompare(b.category) || byName(a, b) : byName,
  )
}

export const AUTH_LABELS: Record<string, string> = {
  none: 'No auth needed',
  bearer: 'API token',
  oauth: 'OAuth',
}

export function authLabel(authType: string): string {
  return AUTH_LABELS[authType] ?? authType
}

export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean)
  const [first, second] = words
  if (!first) return '?'
  if (!second) return first.slice(0, 2).toUpperCase()
  return ((first[0] ?? '') + (second[0] ?? '')).toUpperCase()
}
