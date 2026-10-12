import { AppLink, type Column, type Facet } from '../../patterns'
import { formatDay } from './format'
import { itemPath } from './paths'
import type { Domain, Item } from './types'

export type ItemView = 'active' | 'retired'

export const ITEM_VIEWS: readonly { id: ItemView; label: string }[] = [
  { id: 'active', label: 'Active' },
  { id: 'retired', label: 'Retired' },
]

export function audienceLabel(audience: string): string {
  return audience === 'all' ? 'Everyone' : audience
}

export function domainNames(domains: Domain[], ids: readonly string[]): string {
  const names = new Map(domains.map((d) => [d.id, d.name]))
  return ids.map((id) => names.get(id) ?? id).join(', ')
}

export function matchesItem(row: Item, term: string): boolean {
  const needle = term.trim().toLowerCase()
  return !needle || `${row.title} ${row.statement}`.toLowerCase().includes(needle)
}

export function itemFacets(domains: Domain[]): Facet<Item>[] {
  const names = new Map(domains.map((d) => [d.id, d.name]))
  return [
    {
      key: 'domain',
      label: 'Domain',
      multi: true,
      values: (row) => row.domain_ids.map((id) => names.get(id) ?? id),
    },
    { key: 'verification', label: 'Verification', values: (row) => [row.verification] },
  ]
}

export function itemColumns(domains: Domain[]): Column<Item>[] {
  return [
    {
      id: 'title',
      header: 'Item',
      cell: (row) => <AppLink href={itemPath(row.id)}>{row.title}</AppLink>,
    },
    { id: 'revision', header: 'Revision', cell: (row) => row.revision },
    { id: 'domains', header: 'Domains', cell: (row) => domainNames(domains, row.domain_ids) },
    { id: 'audience', header: 'Audience', cell: (row) => audienceLabel(row.audience) },
    { id: 'verification', header: 'Verification', cell: (row) => row.verification },
    { id: 'updated', header: 'Updated', cell: (row) => formatDay(row.updated_at) },
  ]
}
