import { Button } from '@keboola/design'
import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ListSearch, Timestamp } from '../../patterns'
import { ConfirmAction } from '../../patterns/ConfirmAction'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { toast } from '../../patterns/toast'
import { editorApi, KEYS, readableError, type WorkingCopySummary } from './api'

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

export function hasUnpublishedChanges(copy: WorkingCopySummary): boolean {
  if (copy.access_lost) return false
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

export function WorkingCopiesSection({ client }: { client: ApiClient }) {
  const api = useMemo(() => editorApi(client), [client])
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState<WorkingCopySummary | null>(null)
  const [showAll, setShowAll] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const [term, setTerm] = useState('')
  const list = useMyWorkingCopies(client)
  const remove = useMutation({
    mutationFn: (id: string) => api.remove(id),
    onSuccess: () => {
      setAsking(null)
      void queryClient.invalidateQueries({ queryKey: KEYS.mine })
    },
    meta: { errorShownInline: true },
  })
  const all = (list.data?.pages.flatMap((page) => page.data) ?? []).filter(
    (row) => row.access_lost || hasUnpublishedChanges(row),
  )
  if (all.length === 0) return null
  const filtering = term.trim() !== ''
  const rows = filtering
    ? all.filter((row) => matchesAllTerms(row.title || 'Untitled document', term))
    : all
  const shown = showAll || filtering ? rows : rows.slice(0, VISIBLE)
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
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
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
          {`${expanded ? 'Made in the editor. Only you see them until you publish.' : `${all.length}${list.hasNextPage ? '+' : ''} in the editor: ${all.map((row) => (row.access_lost ? 'an artifact you can no longer open' : row.title || 'Untitled document')).join(', ')}`}`}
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
      <div id="working-copies-list" hidden={!expanded} style={{ padding: '4px 0 6px' }}>
        {(all.length > QUICK_FILTER_THRESHOLD || list.hasNextPage) && (
          <div style={{ margin: '0 0 8px' }}>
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
        <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 4 }}>
          {shown.map((row) => (
            <li
              key={row.id}
              style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}
            >
              <span style={{ flex: '1 1 200px', minWidth: 0 }}>
                <strong style={{ fontWeight: 500 }}>
                  {row.access_lost
                    ? 'Working copy of an artifact you can no longer open'
                    : row.title || 'Untitled document'}
                </strong>
                <span style={{ marginLeft: 8, fontSize: 13, color: 'var(--ds-text-muted)' }}>
                  {row.access_lost
                    ? 'Only deleting is possible · last saved '
                    : `${row.artifact_id ? 'Unpublished changes' : 'New page, never published'} · last saved `}
                  <Timestamp value={row.updated_at} mode="relative" />
                </span>
              </span>
              {!row.access_lost && (
                <Button
                  type="button"
                  variant="secondary"
                  size="small"
                  onClick={() => window.location.assign(editorPath(row.id))}
                >
                  Open
                </Button>
              )}
              <Button type="button" variant="invisible" size="small" onClick={() => setAsking(row)}>
                Discard
              </Button>
            </li>
          ))}
        </ul>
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
      <ConfirmAction
        open={asking !== null}
        title="Discard your unpublished changes?"
        body="Your unpublished text is deleted. Published versions are not affected."
        confirmLabel="Discard"
        busyLabel="Discarding…"
        busy={remove.isPending}
        error={remove.isError ? readableError(remove.error, 'Could not discard it') : undefined}
        onCancel={() => setAsking(null)}
        onConfirm={() => asking && remove.mutate(asking.id)}
      />
    </section>
  )
}
