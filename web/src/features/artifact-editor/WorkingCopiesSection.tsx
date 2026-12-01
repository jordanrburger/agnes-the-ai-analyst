import { Button, Popover } from '@keboola/design'
import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { FilePen } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ListSearch } from '../../patterns'
import { ToolbarButton } from '../../patterns/ToolbarButton'
import { formatNumber } from '../../patterns/numberFormat'
import { relativeAgo } from '../../patterns/moment'
import { ConfirmAction } from '../../patterns/ConfirmAction'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { toast } from '../../patterns/toast'
import { discardBody, pagesNoun } from './documentPages'
import { workingCopyApi, workingCopyKey } from '../agnes-panel/workingCopy'
import { editorApi, KEYS, readableError, type WorkingCopySummary } from './api'
import { useUrlSearchTerm } from '../../patterns/listState'

const VISIBLE = 5

export const editorPath = (id: string) => `/artifacts/edit/${encodeURIComponent(id)}`

export async function startWriting(client: ApiClient): Promise<void> {
  try {
    const created = await editorApi(client).create({ mode: 'document' })
    window.location.assign(editorPath(created.id))
  } catch (error) {
    toast.error(readableError(error, 'Could not start a new document'))
  }
}

export function useMyWorkingCopies(client: ApiClient, enabled = true, fetchAll = false) {
  const api = useMemo(() => editorApi(client), [client])
  const list = useInfiniteQuery({
    queryKey: KEYS.mine,
    queryFn: ({ pageParam }) => api.mine(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => (last.has_more ? (last.next_cursor ?? undefined) : undefined),
    retry: false,
    enabled,
  })
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = list
  const { isFetchNextPageError } = list
  useEffect(() => {
    if (fetchAll && hasNextPage && !isFetchingNextPage && !isFetchNextPageError)
      void fetchNextPage()
  }, [fetchAll, hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage])
  return list
}

export const copyHref = (copy: WorkingCopySummary) =>
  copy.kind === 'html' && copy.artifact_id
    ? `/artifacts/${encodeURIComponent(copy.artifact_id)}`
    : editorPath(copy.id)

export function copyStatus(copy: WorkingCopySummary): string {
  if (copy.kind === 'html') return 'Unpublished changes'
  if (!copy.artifact_id) return 'New artifact, never published'
  return copy.page_id && copy.artifact_title
    ? `Page of ${copy.artifact_title} · Unpublished changes`
    : 'Unpublished changes'
}

export function copyDetail(copy: WorkingCopySummary): string {
  const pending = copy.pending_pages
  const saved = Math.max(
    Date.parse(copy.updated_at),
    copy.pending_pages_updated_at ? Date.parse(copy.pending_pages_updated_at) : 0,
  )
  return [
    `Last saved ${relativeAgo(new Date(saved).toISOString())}`,
    copyStatus(copy),
    pending > 0 ? `${pending} draft ${pagesNoun(pending)}` : null,
  ]
    .filter(Boolean)
    .join(' · ')
}

const ONLY_YOU = 'Only you see them until you publish.'

export function collapsedSummary(rows: WorkingCopySummary[], more = false): string {
  const names = rows
    .map((row) =>
      row.access_lost ? 'an artifact you can no longer open' : row.title || 'Untitled document',
    )
    .join(', ')
  return `${formatNumber(rows.length)}${more ? '+' : ''} with unpublished changes: ${names}`
}

export function hasUnpublishedChanges(copy: WorkingCopySummary): boolean {
  if (copy.access_lost) return false
  if (copy.pending_pages > 0) return true
  return copy.published_revision == null || copy.revision > copy.published_revision
}

export function unpublishedArtifactIds(
  pages: readonly { data: readonly WorkingCopySummary[] }[] | undefined,
): ReadonlySet<string> {
  const ids = new Set<string>()
  for (const page of pages ?? [])
    for (const copy of page.data)
      if (copy.artifact_id && hasUnpublishedChanges(copy)) ids.add(copy.artifact_id)
  return ids
}

export function WorkingCopiesSection({
  client,
  compact = false,
}: {
  client: ApiClient
  compact?: boolean
}) {
  const api = useMemo(() => editorApi(client), [client])
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState<WorkingCopySummary | null>(null)
  const [showAll, setShowAll] = useState(false)
  const list = useMyWorkingCopies(client)
  const all = (list.data?.pages.flatMap((page) => page.data) ?? []).filter(
    (row) => row.access_lost || hasUnpublishedChanges(row),
  )
  const { term, setTerm, committed } = useUrlSearchTerm('copies_q', {
    enabled: !compact,
    count: list.isSuccess && !list.hasNextPage ? all.length : undefined,
  })
  const [expanded, setExpanded] = useState(committed !== '')
  const remove = useMutation({
    mutationFn: (row: WorkingCopySummary) =>
      row.kind === 'html' && row.artifact_id
        ? workingCopyApi(client, row.artifact_id).discard()
        : api.remove(row.id),
    onSuccess: (_result, row) => {
      setAsking(null)
      void queryClient.invalidateQueries({ queryKey: KEYS.mine })
      if (row.artifact_id)
        void queryClient.invalidateQueries({ queryKey: workingCopyKey(row.artifact_id) })
    },
    meta: { success: 'Unpublished changes discarded.', errorShownInline: true },
  })
  if (all.length === 0) return null
  const filtering = term.trim() !== ''
  const rows = filtering
    ? all.filter((row) => matchesAllTerms(row.title || 'Untitled document', term))
    : all
  const shown = showAll || filtering ? rows : rows.slice(0, VISIBLE)
  const listBody = (
    <div id="working-copies-list" hidden={!expanded && !compact} style={{ padding: '4px 0 6px' }}>
      {(all.length > QUICK_FILTER_THRESHOLD ||
        list.hasNextPage ||
        (term !== '' && all.length > 0)) && (
        <div className="tw:m-0 tw:mb-2">
          <ListSearch
            count={all.length}
            noun={{ one: 'working copy', other: 'working copies' }}
            value={term}
            onChange={setTerm}
          />
        </div>
      )}
      {filtering && rows.length === 0 && (
        <p style={{ margin: '0 0 8px', fontSize: 13, color: 'var(--ds-text-muted)' }}>
          No working copy matches. Clear the search to see them all.
        </p>
      )}
      <div className="copies-list" data-divided={compact || undefined}>
        {shown.map((row) => {
          const rowTitle = row.access_lost
            ? 'Working copy of an artifact you can no longer open'
            : row.title || 'Untitled document'
          return (
            <div className="copies-row" key={row.id}>
              <div className="copies-row__text">
                <span className="copies-row__title" title={rowTitle}>
                  {rowTitle}
                </span>
                <span className="copies-row__sub">
                  {row.access_lost ? 'Only deleting is possible' : copyDetail(row)}
                </span>
              </div>
              <div className="copies-row__actions">
                {!row.access_lost && (
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    onClick={() => window.location.assign(copyHref(row))}
                  >
                    Open
                  </Button>
                )}
                <Button
                  type="button"
                  variant="invisible"
                  size="small"
                  onClick={() => setAsking(row)}
                >
                  Discard
                </Button>
              </div>
            </div>
          )
        })}
      </div>
      {list.hasNextPage && (
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          {list.isFetchingNextPage
            ? 'Loading…'
            : list.isFetchNextPageError
              ? 'Could not load the rest. Retry'
              : 'Load more'}
        </Button>
      )}
      {!filtering && rows.length > VISIBLE && (
        <Button
          type="button"
          variant="invisible"
          size="small"
          onClick={() => setShowAll((all) => !all)}
        >
          {showAll ? 'Show fewer' : `Show all ${rows.length}`}
        </Button>
      )}
    </div>
  )
  const confirmDiscard = (
    <ConfirmAction
      open={asking !== null}
      title="Discard your unpublished changes?"
      body={discardBody(asking?.pending_pages ?? 0)}
      confirmLabel="Discard"
      busyLabel="Discarding…"
      busy={remove.isPending}
      error={remove.isError ? readableError(remove.error, 'Could not discard it') : undefined}
      onCancel={() => setAsking(null)}
      onConfirm={() => asking && remove.mutate(asking)}
    />
  )
  if (compact)
    return (
      <>
        <Popover>
          <Popover.Trigger asChild>
            <ToolbarButton icon={<FilePen aria-hidden size={16} />}>
              {`${formatNumber(all.length)}${list.hasNextPage ? '+' : ''} unpublished`}
            </ToolbarButton>
          </Popover.Trigger>
          <Popover.Content
            align="end"
            collisionPadding={16}
            className="tw:p-4"
            style={{ width: 420, maxWidth: 'calc(100vw - 32px)' }}
            tabIndex={-1}
            aria-labelledby="working-copies-heading"
            onOpenAutoFocus={(event) => {
              event.preventDefault()
              ;(event.currentTarget as HTMLElement | null)?.focus()
            }}
          >
            <h2 id="working-copies-heading" style={{ margin: 0, fontSize: 14, fontWeight: 600 }}>
              Unpublished changes
            </h2>
            <p style={{ margin: '2px 0 4px', fontSize: 13, color: 'var(--ds-text-muted)' }}>
              {ONLY_YOU}
            </p>
            {listBody}
          </Popover.Content>
        </Popover>
        {confirmDiscard}
      </>
    )
  return (
    <section
      aria-labelledby="working-copies-heading"
      style={{
        margin: '0 0 16px',
        padding: '6px 8px 6px 16px',
        borderRadius: 'var(--ds-radius-md)',
        background: 'var(--ds-surface-sunken)',
      }}
    >
      <div className="tw:flex tw:items-center tw:gap-2 tw:min-w-0">
        <h2
          id="working-copies-heading"
          style={{ margin: 0, fontSize: 14, fontWeight: 600, whiteSpace: 'nowrap' }}
        >
          Unpublished changes
        </h2>
        <span
          style={{
            flex: '1 1 auto',
            minWidth: 0,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            fontSize: 13,
            color: 'var(--ds-text-muted)',
          }}
        >
          {expanded ? ONLY_YOU : collapsedSummary(all, list.hasNextPage)}
        </span>
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-expanded={expanded}
          aria-controls="working-copies-list"
          aria-label={expanded ? 'Hide unpublished changes' : 'Show unpublished changes'}
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded ? 'Hide' : 'Show'}
        </Button>
      </div>
      {listBody}
      {confirmDiscard}
    </section>
  )
}
