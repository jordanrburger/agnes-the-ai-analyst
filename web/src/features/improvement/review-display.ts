import type { IndexDisplay, IndexGrouping, IndexOrdering } from '../../patterns'
import { ORDER_LABELS } from '../../patterns/indexDisplay'
import { queueOrder } from './proposalList'
import { STATUS_GROUP_LABELS, STATUS_GROUPS, statusGroup, statusOrder } from './review-status'
import type { ReviewDisplaySearch } from './reviewQueue'
import type { ProposalSummary } from './types'

const WAITING_ORDERINGS: readonly IndexOrdering<ProposalSummary>[] = [
  { id: 'next', label: 'What you can decide first', compare: statusOrder },
  { id: 'newest', label: ORDER_LABELS.created, compare: queueOrder },
]

const WAITING_GROUPINGS: readonly IndexGrouping<ProposalSummary>[] = [
  {
    id: 'status',
    label: 'Status',
    groupOf: (row) => STATUS_GROUP_LABELS[statusGroup(row)],
    order: STATUS_GROUPS.map((group) => STATUS_GROUP_LABELS[group]),
  },
  { id: 'none', label: 'None' },
]

export const waitingDisplay = (
  search: ReviewDisplaySearch,
  update: (patch: ReviewDisplaySearch) => void,
): IndexDisplay<ProposalSummary> => ({
  ordering: {
    items: WAITING_ORDERINGS,
    value: search.order ?? 'next',
    onChange: (id) => update({ order: id === 'newest' ? 'newest' : undefined }),
  },
  grouping: {
    items: WAITING_GROUPINGS,
    value: search.group ?? 'status',
    onChange: (id) => update({ group: id === 'none' ? 'none' : undefined }),
  },
  changed: search.order !== undefined || search.group !== undefined,
  onReset: () => update({ order: undefined, group: undefined }),
})
