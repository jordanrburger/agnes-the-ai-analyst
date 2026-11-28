import { StatusMark, TitleCell, Timestamp, type Column, type Facet } from '../../patterns'
import { autopilotOn } from './autopilot'
import { DomainCell } from './DomainCell'
import { DISPUTED_LABEL } from '../memory-common/words'
import { domainLabel, ITEM_VERIFICATION_LABELS, label } from './format'
import type { ItemFacetCounts } from './itemList'
import { itemPath } from './paths'
import { ReachCell } from './ReachCell'
import type { Domain, Item } from './types'

export type ItemView = 'active' | 'retired'

export const ITEM_VIEWS: readonly { id: ItemView; label: string }[] = [
  { id: 'active', label: 'Active' },
  { id: 'retired', label: 'Retired' },
]

export function itemFacets(domains: Domain[], counts: ItemFacetCounts = {}): Facet<Item>[] {
  const facets: Facet<Item>[] = [
    {
      key: 'domain',
      label: 'Domain',
      multi: true,
      values: (row) => row.domain_ids.map((id) => domainLabel(domains, id)),
      ...(counts.domain ? { counts: counts.domain } : {}),
    },
    {
      key: 'verification',
      label: 'Verification',
      values: (row) => [label(ITEM_VERIFICATION_LABELS, row.verification)],
      options: Object.values(ITEM_VERIFICATION_LABELS),
      order: Object.values(ITEM_VERIFICATION_LABELS),
      ...(counts.verification ? { counts: counts.verification } : {}),
    },
  ]
  return autopilotOn() ? [] : facets
}

export function itemColumns(domains: Domain[]): Column<Item>[] {
  const columns: Column<Item>[] = [
    {
      id: 'title',
      header: 'Item',
      cell: (row) => (
        <TitleCell
          href={itemPath(row.id)}
          title={row.title}
          description={row.statement}
          badge={row.disputed ? <StatusMark tone="needs-you" label={DISPUTED_LABEL} /> : undefined}
        />
      ),
    },
    {
      id: 'reaches',
      header: 'Reaches',
      cell: (row) => (
        <ReachCell shared={row.shared_with} domains={domains} retired={row.status !== 'active'} />
      ),
    },
    {
      id: 'domain',
      header: 'Domain',
      compact: 'hide',
      cell: (row) => (
        <DomainCell
          domainIds={row.domain_ids}
          unsharedIds={row.shared_with.unshared_domains}
          domains={domains}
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
  return autopilotOn()
    ? columns.filter((column) => column.id !== 'domain' && column.id !== 'verification')
    : columns
}
