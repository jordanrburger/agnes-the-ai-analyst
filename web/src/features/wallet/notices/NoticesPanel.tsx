import { Button, Select, type SelectItem } from '@keboola/design'
import { useInfiniteQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { IndexSection, Note } from '../../../patterns'
import { NOTICE_LIMIT, noticesKeys, type NoticeCursor, type NoticesApi } from '../api/notices'
import { errorText } from '../format'
import { noticeColumns } from './columns'
import { NOTICE_KINDS } from './kinds'
import { NOTICE_STATUSES, type NoticeSearch, type NoticeStatus } from './search'
import { pluralWord } from '../../../patterns/pluralize'
import { useUrlSearchTerm } from '../../../patterns/listState'

const ANY_KIND = 'any'
const ANY_STATUS = 'all'

const STATUS_LABELS: Record<NoticeStatus, string> = {
  open: 'Open',
  unresolved: 'Unresolved',
  acknowledged: 'Acknowledged',
  resolved: 'Resolved',
}

const STATUS_ITEMS: SelectItem[] = [
  { value: ANY_STATUS, label: 'All statuses' },
  ...NOTICE_STATUSES.map((value) => ({ value, label: STATUS_LABELS[value] })),
]

const KIND_ITEMS: SelectItem[] = [
  { value: ANY_KIND, label: 'Any kind' },
  ...Object.entries(NOTICE_KINDS).map(([value, text]) => ({ value, label: text.label })),
]

export interface NoticesPanelProps {
  client: NoticesApi
  search: NoticeSearch
  onSearch: (next: NoticeSearch) => void
  network?: string | null
  liveCount?: number
  canChat?: boolean
  canManage?: boolean
}

function LiveNote({ liveCount }: { liveCount?: number }) {
  const live =
    liveCount === undefined
      ? 'Live conditions appear at the top of the page while they last.'
      : liveCount === 0
        ? 'No live conditions right now.'
        : `${liveCount} live ${pluralWord(liveCount, 'condition is', 'conditions are')} shown at the top of the page while ${pluralWord(liveCount, 'it lasts', 'they last')}.`
  return (
    <section aria-label="Live conditions and the notice log">
      <Note tone="neutral">
        <span>
          {live} The log below keeps every notice that was raised, including those whose condition
          has ended. A notice that was sent is not the same as handled.
        </span>
      </Note>
    </section>
  )
}

export function NoticesPanel({
  client,
  search,
  onSearch,
  network,
  liveCount,
  canChat = false,
  canManage = false,
}: NoticesPanelProps) {
  const kind = search.kind ?? ''
  const status = search.status
  const filtered = Boolean(kind || status || search.q)
  const { term, setTerm } = useUrlSearchTerm('q', { search })
  const columns = useMemo(
    () => noticeColumns(network, canChat, canManage),
    [network, canChat, canManage],
  )
  const notices = useInfiniteQuery({
    queryKey: noticesKeys.list(search),
    queryFn: ({ pageParam }) => client.list(search, pageParam),
    initialPageParam: undefined as NoticeCursor | undefined,
    getNextPageParam: (last) => {
      const oldest = last[last.length - 1]
      return last.length === NOTICE_LIMIT && oldest
        ? { before: oldest.created_at, id: oldest.id }
        : undefined
    },
  })
  const rows = notices.data?.pages.flat()
  return (
    <>
      <LiveNote liveCount={liveCount} />
      <IndexSection
        title="Notice log"
        search={{
          label: 'Search notices',
          placeholder: 'Title or message…',
          value: term,
          onChange: setTerm,
          server: true,
        }}
        actions={
          <div className="tw:flex tw:items-center tw:gap-2">
            <Select
              id="wallet-notice-kind"
              aria-label="Notice kind"
              items={KIND_ITEMS}
              value={kind || ANY_KIND}
              onValueChange={(value) =>
                onSearch({ ...search, kind: value === ANY_KIND ? undefined : value })
              }
            />
            <Select
              id="wallet-notice-status"
              aria-label="Notice status"
              items={STATUS_ITEMS}
              value={status ?? ANY_STATUS}
              onValueChange={(value) =>
                onSearch({
                  ...search,
                  status: NOTICE_STATUSES.find((s) => s === value),
                })
              }
            />
            {filtered && (
              <Button type="button" variant="secondary" size="small" onClick={() => onSearch({})}>
                Clear filters
              </Button>
            )}
          </div>
        }
        query={{
          data: rows,
          isPending: notices.isPending,
          isError: notices.isError && !notices.isFetchNextPageError,
          error: notices.isFetchNextPageError ? null : notices.error,
        }}
        count={{ noun: 'notice' }}
        body={{
          columns,
          rowKey: (n) => n.id,
          messages: {
            loading: 'Loading notices…',
            empty: filtered ? 'No notices match the selected filters.' : 'No wallet notices yet.',
            failed: notices.error
              ? 'Failed to load notices: ' + errorText(notices.error)
              : undefined,
          },
        }}
      />
      {notices.isFetchNextPageError && (
        <p role="alert">Failed to load older notices: {errorText(notices.error)}</p>
      )}
      {notices.hasNextPage && (
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={notices.isFetchingNextPage}
          onClick={() => void notices.fetchNextPage()}
        >
          {notices.isFetchingNextPage ? 'Loading…' : 'Load older'}
        </Button>
      )}
    </>
  )
}
