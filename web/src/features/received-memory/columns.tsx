import { ReadMore, RowActions, StatusMark, type Column, type RowAction } from '../../patterns'
import { currentBrand } from '../../brand'
import { DISPUTED_LABEL } from '../memory-common/words'
import type { ReceivedItem } from './api'
import { pluralize } from '../../patterns/pluralize'

export type ReceivedView = 'used' | 'dismissed'

export const DISMISS_LABEL = 'Dismiss'
export const RESTORE_LABEL = 'Restore'
export const REPORT_LABEL = 'Report a problem'

export const RECEIVED_VIEWS: { id: ReceivedView; label: string }[] = [
  { id: 'used', label: 'Used for you' },
  { id: 'dismissed', label: 'Dismissed' },
]

export function inView(item: ReceivedItem, view: ReceivedView): boolean {
  return view === 'dismissed' ? item.dismissed : !item.dismissed
}

export const itemSearchText = (item: ReceivedItem): string[] => [item.title, item.statement]

export function taughtIn(count: number): string {
  if (count === 0) return 'Added by a reviewer'
  return `Taught in ${pluralize(count, 'conversation')}`
}

export const RECEIVED_COLUMNS: Column<ReceivedItem>[] = [
  {
    id: 'title',
    header: 'Item',
    cell: (item) => (
      <>
        {item.disputed && (
          <>
            <StatusMark tone="needs-you" label={DISPUTED_LABEL} />{' '}
          </>
        )}
        {item.title || 'Untitled'}
      </>
    ),
  },
  {
    id: 'statement',
    get header() {
      return `What ${currentBrand().full} uses`
    },
    cell: (item) => <ReadMore lines={3}>{item.statement}</ReadMore>,
  },
  {
    id: 'domain',
    header: 'Domain',
    cell: (item) => item.domain_names.join(', ') || 'No domain',
  },
  { id: 'evidence', header: 'Why you receive it', cell: (item) => taughtIn(item.evidence_count) },
]

export function receivedRowActions(
  item: ReceivedItem,
  handlers: {
    onDismiss: (item: ReceivedItem) => void
    onRestore: (item: ReceivedItem) => void
    onReport: (item: ReceivedItem) => void
  },
  busy: boolean,
) {
  const actions: RowAction[] = [
    item.dismissed
      ? { label: RESTORE_LABEL, disabled: busy, onClick: () => handlers.onRestore(item) }
      : { label: DISMISS_LABEL, disabled: busy, onClick: () => handlers.onDismiss(item) },
    { label: REPORT_LABEL, onClick: () => handlers.onReport(item) },
  ]
  return <RowActions actions={actions} />
}
