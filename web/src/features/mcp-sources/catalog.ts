import type { CatalogEntry } from './types'
import { ORDER_LABELS } from '../../patterns/indexDisplay'

export type CatalogSort = 'name' | 'category'

export const SORT_LABELS: Record<CatalogSort, string> = {
  name: ORDER_LABELS.name,
  category: 'Category',
}

export const ALL_CATEGORIES = 'all'

export function toIdentifier(raw: string): string {
  const cleaned = raw
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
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

export function endpointParams(entry: CatalogEntry) {
  return entry.endpoint_params ?? []
}

export function resolveEndpoint(entry: CatalogEntry, values: Record<string, string>): string {
  return endpointParams(entry).reduce(
    (url, param) => url.split(`{${param.key}}`).join((values[param.key] ?? '').trim()),
    entry.endpoint,
  )
}

export function paramErrors(
  entry: CatalogEntry,
  values: Record<string, string>,
): Record<string, string> {
  const errors: Record<string, string> = {}
  const authority = entry.endpoint.split('://')[1]?.split('/')[0] ?? ''
  for (const param of endpointParams(entry)) {
    const value = (values[param.key] ?? '').trim()
    if (!value) errors[param.key] = `Enter ${param.label.toLowerCase()}.`
    else if (authority.includes(`{${param.key}}`) && !/^[A-Za-z0-9][A-Za-z0-9-]*$/.test(value)) {
      errors[param.key] =
        `Enter ${param.label.toLowerCase()} using only letters, digits and hyphens: the first part of the address, without dots.`
    } else if (!/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(value) || value.includes('..')) {
      errors[param.key] =
        `${param.label} may contain only letters, digits, dots, hyphens and underscores.`
    }
  }
  if (Object.keys(errors).length > 0) return errors
  try {
    const url = new URL(resolveEndpoint(entry, values))
    if (url.protocol !== 'https:' && url.protocol !== 'http:') throw new Error('scheme')
  } catch {
    const first = endpointParams(entry)[0]
    if (first)
      errors[first.key] = `That doesn't make a valid address. Check ${first.label.toLowerCase()}.`
  }
  return errors
}
