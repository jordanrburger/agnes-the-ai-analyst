import { Alert, Button } from '@keboola/design'
import { useInfiniteQuery } from '@tanstack/react-query'
import { useState } from 'react'
import {
  DebouncedSearchInput,
  FactList,
  QUICK_FILTER_THRESHOLD,
  SidePanel,
  StateView,
  Timestamp,
  type Fact,
} from '../../patterns'
import { ADMIN_DIRECTORY_KEY, importHistory, type ImportHistoryItem } from './api'
import { laterApplied, type RevertTarget } from './revertTarget'

const STATUS: Record<ImportHistoryItem['status'], string> = {
  planned: 'Planned, not applied',
  applied: 'Applied',
  refused: 'Refused by a guard',
  expired: 'Expired',
  reverted: 'Reverted',
  superseded: 'Discarded by a later revert',
}

function describe(item: ImportHistoryItem): string {
  const { added, changed, removed, no_change } = item.summary
  if (no_change) return `${item.mode} via ${item.channel} · no change`
  const undo = item.reverts ? ', undoes an earlier import' : ''
  const discarded =
    item.status === 'superseded' ? ', in force again once that revert is reverted' : ''
  return `${item.mode} via ${item.channel}${undo}${discarded} · +${added} ~${changed} −${removed}`
}

export function ImportHistoryPanel({
  source,
  onClose,
  onRevert,
}: {
  source: string
  onClose: () => void
  onRevert: (target: RevertTarget) => void
}) {
  const [q, setQ] = useState('')
  const history = useInfiniteQuery({
    queryKey: [...ADMIN_DIRECTORY_KEY, 'history', source, q],
    queryFn: ({ pageParam }) => importHistory(source, { cursor: pageParam, q }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.has_more ? (last.next_cursor ?? null) : null),
  })
  const items = history.data?.pages.flatMap((page) => page.data) ?? []
  const facts: Fact[] = items.map((item, index) => ({
    label: STATUS[item.status],
    key: item.plan_id,
    value: (
      <>
        {describe(item)} · <Timestamp value={item.applied_at ?? item.created_at} />{' '}
        {item.revertable && (
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() =>
              onRevert({ source, importId: item.plan_id, later: laterApplied(items, index) })
            }
          >
            Revert
          </Button>
        )}
      </>
    ),
  }))
  return (
    <SidePanel
      open
      onOpenChange={(open) => !open && onClose()}
      title={`History of ${source}`}
      subtitle="The last 20 applied imports. Revert shows what changes before anything is written."
    >
      {(items.length > QUICK_FILTER_THRESHOLD || history.hasNextPage || q !== '') && (
        <DebouncedSearchInput
          q={q}
          label="Search the imports"
          placeholder="Search by mode, channel, status or date"
          onCommit={setQ}
        />
      )}
      {history.isPending && <StateView state="loading" message="Loading the history…" />}
      {history.isError && <Alert variant="error">The history did not load.</Alert>}
      {history.isSuccess && items.length === 0 && (
        <p>{q ? 'No import matches.' : `No imports of ${source} yet.`}</p>
      )}
      {facts.length > 0 && (
        <FactList layout="properties" wrapLabels label={`Imports of ${source}`} facts={facts} />
      )}
      {history.hasNextPage && (
        <Button
          type="button"
          variant="secondary"
          isLoading={history.isFetchingNextPage}
          onClick={() => void history.fetchNextPage()}
        >
          Load more
        </Button>
      )}
    </SidePanel>
  )
}
