import { useInfiniteQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { loadFailureReason } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { IndexBody, LoadMore, Timestamp, formatNumber, type Column } from '../../patterns'
import type { Rating, RatingsPage } from './api'

const RATINGS_PAGE = 50

export const DECISION_LABELS: Record<string, string> = {
  normal: 'Normal',
  restrict: 'Restricted',
  erase: 'To be erased',
  pending: 'Not checked yet',
}

export const SOURCE_LABELS: Record<string, string> = {
  analyst: 'Claude Code session',
  chat: 'Chat',
}

const ANSWER_LABELS: Record<string, string> = { yes: 'Yes', no: 'No' }

export function categoryText(name: string, entry: Rating['categories'][string]): string {
  const score = entry.score == null ? '—' : formatNumber(entry.score, { digits: 1 })
  return `${name} ${score} ${ANSWER_LABELS[entry.decision] ?? '—'}`
}

export function ratingColumns({
  owner,
  action,
}: {
  owner: boolean
  action?: (row: Rating) => ReactNode
}): Column<Rating>[] {
  const columns: Column<Rating>[] = [
    {
      id: 'session',
      header: 'Session',
      cell: (row) => (
        <span className="tw:flex tw:flex-col">
          <span>{SOURCE_LABELS[row.source] ?? row.source}</span>
          <small className="tw:text-muted-foreground">{row.thread_id}</small>
          {owner ? (
            <small className="tw:text-muted-foreground">{row.user_id ?? 'no owner'}</small>
          ) : null}
        </span>
      ),
    },
    {
      id: 'decision',
      header: 'Decision',
      cell: (row) => DECISION_LABELS[row.decision] ?? row.decision,
    },
    {
      id: 'categories',
      header: 'Categories',
      cell: (row) => {
        const entries = Object.entries(row.categories)
        return entries.length === 0 ? (
          '—'
        ) : (
          <ul className="tw:m-0 tw:list-none tw:p-0">
            {entries.map(([name, entry]) => (
              <li key={name}>{categoryText(name, entry)}</li>
            ))}
          </ul>
        )
      },
    },
    { id: 'provider', header: 'Provider', cell: (row) => row.provider ?? '—' },
    {
      id: 'rated',
      header: 'Rated',
      cell: (row) => (row.rated_at ? <Timestamp value={row.rated_at} /> : '—'),
    },
  ]
  if (action) columns.push({ id: 'action', header: 'Action', cell: action })
  return columns
}

const ratingDisabled = (error: unknown): boolean =>
  error instanceof ApiError &&
  error.status === 404 &&
  (error.detail as { error?: string } | undefined)?.error === 'session_sensitivity_disabled'

export function RatingsTable({
  queryKey,
  load,
  columns,
  empty,
  disabledNote,
}: {
  queryKey: readonly unknown[]
  load: (offset: number, limit: number) => Promise<RatingsPage>
  columns: Column<Rating>[]
  empty: string
  disabledNote?: ReactNode
}) {
  const ratings = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) => load(pageParam, RATINGS_PAGE),
    retry: (count, error) => !ratingDisabled(error) && count < 1,
    initialPageParam: 0,
    getNextPageParam: (last) => {
      const next = last.offset + last.rows.length
      return next < last.total ? next : undefined
    },
  })
  const rows = ratings.data?.pages.flatMap((page) => page.rows) ?? []
  const total = ratings.data?.pages[0]?.total ?? 0
  if (disabledNote && ratingDisabled(ratings.error)) return disabledNote
  return (
    <IndexBody<Rating>
      columns={columns}
      rows={rows}
      rowKey={(row) => `${row.source}/${row.thread_id}`}
      state={
        ratings.isPending
          ? 'loading'
          : ratings.isError
            ? 'failed'
            : rows.length === 0
              ? 'empty'
              : 'ready'
      }
      onRetry={() => void ratings.refetch()}
      tableClassName="ds-table"
      messages={{
        loading: 'Loading ratings…',
        empty,
        failed: `Failed to load ratings. ${loadFailureReason(ratings.error)}`,
      }}
      footer={
        rows.length > 0 ? (
          <LoadMore
            hasMore={ratings.hasNextPage}
            busy={ratings.isFetchingNextPage}
            onLoad={() => void ratings.fetchNextPage()}
            shown={{ count: rows.length, noun: `of ${formatNumber(total)} ratings` }}
          />
        ) : undefined
      }
    />
  )
}
