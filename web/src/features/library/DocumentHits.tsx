import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import { StateView } from '../../patterns/StateView'
import { DocumentResults } from '../chat/DocumentResults'
import { documentSearchFromResponse, type DocumentSearchResponse } from '../chat/documentSearch'
import { askAboutFilesInChat, type FoundDocument } from '../chat/foundDocuments'

const fileDetails = (document: FoundDocument) =>
  document.collectionSlug && document.fileId
    ? `/library/${encodeURIComponent(document.collectionSlug)}/f/${encodeURIComponent(document.fileId)}`
    : null

const MIN_TERM = 2
const QUERY_MAX = 2000
const WAIT_MS = 350
const SHOWN_HITS = 20

const useSettled = (value: string) => {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), WAIT_MS)
    return () => window.clearTimeout(timer)
  }, [value])
  return settled
}

export const searchDocuments = async (
  api: ApiClient,
  q: string,
  collectionId: string | undefined,
): Promise<DocumentSearchResponse> => {
  try {
    const value = await unwrap(
      api.GET('/api/collections/search', {
        params: {
          query: { q, k: SHOWN_HITS, ...(collectionId ? { corpus_id: collectionId } : {}) },
        },
      }),
    )
    return { ok: true, value }
  } catch (error) {
    if (error instanceof ApiError) return { ok: false, status: error.status, detail: error.body }
    return { ok: false, status: 0, detail: String(error) }
  }
}

export const DocumentHits = ({
  search: runSearch,
  q,
  title,
  emptyText,
  collectionId,
  hidden,
  detailsHref,
  showCollection = false,
}: {
  search: (q: string) => Promise<DocumentSearchResponse>
  q: string
  title: string
  emptyText: string
  collectionId?: string
  hidden?: ReadonlySet<string>
  detailsHref?: (document: FoundDocument) => string | null
  showCollection?: boolean
}) => {
  const term = useSettled(q.trim())
  const tooLong = Array.from(term).length > QUERY_MAX
  const query = useQuery({
    queryKey: ['documents-search', collectionId ?? 'all', term],
    queryFn: () => runSearch(term),
    enabled: term.length >= MIN_TERM && !tooLong,
    retry: false,
    staleTime: 5_000,
    meta: { errorShownInline: true },
  })
  const search = useMemo(() => {
    if (!query.data) return null
    const found = documentSearchFromResponse(
      { query: term, ...(collectionId ? { collection_id: collectionId } : {}) },
      query.data,
    )
    if (!found || found.outcome || !hidden) return found
    const documents = found.documents.filter(
      (document) => !document.nameOnly && !hidden.has(document.fileId),
    )
    return documents.length > 0 ? { ...found, documents } : null
  }, [query.data, term, collectionId, hidden])
  if (term.length < MIN_TERM) return null
  return (
    <section aria-label={title} className="tw:mt-4 tw:flex tw:flex-col tw:gap-2">
      <h3 className="tw:m-0 tw:text-sm tw:font-semibold">{title}</h3>
      <div aria-live="polite">
        {tooLong ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Shorten your search to 2,000 characters to look inside files.
          </p>
        ) : query.isPending || q.trim() !== term ? (
          <StateView state="loading" message="Searching inside files…" />
        ) : search && search.outcome?.kind !== 'no_match' ? (
          <DocumentResults
            search={search}
            onRetry={() => void query.refetch()}
            retryDisabledReason={query.isFetching ? 'Searching again…' : undefined}
            onAskAbout={(chosen) => void askAboutFilesInChat(chosen)}
            detailsHref={detailsHref ?? fileDetails}
            showCollection={showCollection}
          />
        ) : (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{emptyText}</p>
        )}
      </div>
    </section>
  )
}
