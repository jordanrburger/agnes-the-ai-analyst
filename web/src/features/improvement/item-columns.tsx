import { TitleCell, Timestamp, type Column, type Facet } from '../../patterns'
import { ITEM_VERIFICATION_LABELS, label, SharedWithCell } from './format'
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

export function itemSearchText(row: Item): string[] {
  return [row.title, row.statement]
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
    {
      key: 'verification',
      label: 'Verification',
      values: (row) => [label(ITEM_VERIFICATION_LABELS, row.verification)],
    },
  ]
}

export function itemColumns(domains: Domain[]): Column<Item>[] {
  return [
    {
      id: 'title',
      header: 'Item',
      cell: (row) => (
        <TitleCell href={itemPath(row.id)} title={row.title} description={row.statement} />
      ),
    },
    {
      id: 'shared',
      header: 'Shared with',
      cell: (row) => (
        <SharedWithCell
          shared={row.shared_with}
          domainIds={row.domain_ids}
          domains={domains}
          retired={row.status !== 'active'}
        />
      ),
    },
    {
      id: 'verification',
      header: 'Verification',
      cell: (row) => label(ITEM_VERIFICATION_LABELS, row.verification),
    },
    { id: 'updated', header: 'Updated', cell: (row) => <Timestamp value={row.updated_at} /> },
  ]
}
