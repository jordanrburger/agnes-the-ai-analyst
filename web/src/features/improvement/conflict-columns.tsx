import { type Column } from '../../patterns'
import type { ProposalSummary } from './types'
import { pluralize } from '../../patterns/pluralize'

export function itemsInvolved(row: ProposalSummary): string {
  const items = row.conflict_items ?? []
  const named = items.flatMap((item) => (item.title ? [item.title] : []))
  const hidden = items.length - named.length
  const outside = pluralize(hidden, 'item outside your domains', 'items outside your domains')
  return [...named, ...(hidden > 0 ? [outside] : [])].join(' · ')
}

export const ITEMS_INVOLVED_COLUMN: Column<ProposalSummary> = {
  id: 'items',
  header: 'Items involved',
  cell: itemsInvolved,
}

export function withItemsInvolved(columns: Column<ProposalSummary>[]): Column<ProposalSummary>[] {
  const at = columns.findIndex((column) => column.id === 'title') + 1
  return [...columns.slice(0, at), ITEMS_INVOLVED_COLUMN, ...columns.slice(at)]
}
