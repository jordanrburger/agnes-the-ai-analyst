import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useId, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import { StateView } from '../../patterns/StateView'
import { DocumentPreviewPanel } from '../chat/DocumentPreviewPanel'
import { DocumentResults } from '../chat/DocumentResults'
import { FilePreviewDialog } from '../chat/FilePreviewDialog'
import { previewId } from '../chat/documentPreview'
import type { PreviewTarget } from '../chat/sessionFiles'
import type { DocumentPane } from '../chat/useDocumentPane'
import { documentSearchFromResponse, type DocumentSearchResponse } from '../chat/documentSearch'
import { askAboutFilesInChat, type FoundDocument } from '../chat/foundDocuments'

const fileDetails = (document: FoundDocument) =>
  document.collectionSlug && document.fileId
    ? `/library/${encodeURIComponent(document.collectionSlug)}/f/${encodeURIComponent(document.fileId)}`
    : null

const formatsPhrase = (formats: readonly string[]) => {
  const names = formats.map((format) => format.toUpperCase())
  return names.length > 1 ? `${names.slice(0, -1).join(', ')} or ${names.at(-1)}` : (names[0] ?? '')
}

const QUERY_MAX = 2000
const WAIT_MS = 350
const SHOWN_HITS = 20

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const needsRephrasing = (response: DocumentSearchResponse) =>
  !response.ok &&
  isRecord(response.detail) &&
  isRecord(response.detail.detail) &&
  response.detail.detail.reason === 'no_usable_term'

const withoutResults = (response: DocumentSearchResponse): DocumentSearchResponse =>
  response.ok && isRecord(response.value)
    ? { ...response, value: { ...response.value, results: [] } }
    : response

const useSettled = (value: string) => {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), WAIT_MS)
    return () => window.clearTimeout(timer)
  }, [value])
  return settled
}

const useSheetPane = (): DocumentPane => {
  const [shown, setShown] = useState<{ document: FoundDocument; id: string } | null>(null)
  const open = useCallback((document: FoundDocument, anchor: string) => {
    const id = previewId(anchor, document)
    setShown((current) => (current?.id === id ? null : { document, id }))
  }, [])
  const close = useCallback(() => setShown(null), [])
  return { document: shown?.document ?? null, id: shown?.id ?? null, open, close }
}

export interface SearchNarrowing {
  formats?: readonly string[]
}

export const searchDocuments = async (
  api: ApiClient,
  q: string,
  collectionId: string | undefined,
  signal?: AbortSignal,
  narrow: SearchNarrowing = {},
): Promise<DocumentSearchResponse> => {
  try {
    const value = await unwrap(
      api.GET('/api/collections/search', {
        params: {
          query: {
            q,
            k: SHOWN_HITS,
            body_only: true,
            ...(collectionId ? { corpus_id: collectionId } : {}),
            ...(narrow.formats?.length
              ? { format: narrow.formats.map((format) => format.toLowerCase()) }
              : {}),
          },
        },
        signal,
      }),
    )
    return { ok: true, value }
  } catch (error) {
    if (signal?.aborted) throw error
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
  minTerm = 2,
  formats,
}: {
  search: (
    q: string,
    signal: AbortSignal,
    narrow: SearchNarrowing,
  ) => Promise<DocumentSearchResponse>
  q: string
  title: string
  emptyText: string
  collectionId?: string
  hidden?: ReadonlySet<string>
  detailsHref?: (document: FoundDocument) => string | null
  showCollection?: boolean
  minTerm?: number
  formats?: readonly string[]
}) => {
  const term = useSettled(q.trim())
  const anchor = useId()
  const pane = useSheetPane()
  const [whole, setWhole] = useState<PreviewTarget | null>(null)
  const tooLong = Array.from(term).length > QUERY_MAX
  const query = useQuery({
    queryKey: [
      'documents-search',
      collectionId ?? 'all',
      term,
      [...(formats ?? [])].sort().join(','),
    ],
    queryFn: ({ signal }) => runSearch(term, signal, { formats }),
    enabled: term.length >= minTerm && !tooLong,
    retry: false,
    staleTime: 5_000,
    meta: { errorShownInline: true },
  })
  const search = useMemo(() => {
    if (!query.data) return null
    const args = {
      query: term,
      ...(collectionId ? { collection_id: collectionId } : {}),
    }
    const found = documentSearchFromResponse(args, query.data)
    if (!found || found.outcome) return found
    const documents = found.documents.filter(
      (document) => !document.nameOnly && !hidden?.has(document.fileId),
    )
    if (documents.length > 0) return { ...found, documents }
    return documentSearchFromResponse(args, withoutResults(query.data))
  }, [query.data, term, collectionId, hidden])
  if (term.length < minTerm) return null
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
        ) : query.data && needsRephrasing(query.data) ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Add a more specific word to look inside files.
          </p>
        ) : search && search.outcome?.kind !== 'no_match' ? (
          <DocumentResults
            search={search}
            onRetry={() => void query.refetch()}
            retryDisabledReason={query.isFetching ? 'Searching again…' : undefined}
            onAskAbout={(chosen) => void askAboutFilesInChat(chosen)}
            detailsHref={detailsHref ?? fileDetails}
            showCollection={showCollection}
            onPreview={pane.open}
            previewing={pane.id}
            anchor={anchor}
          />
        ) : (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            {formats?.length
              ? `No ${formatsPhrase(formats)} file you can open mentions “${term}” inside.`
              : emptyText}
          </p>
        )}
      </div>
      <DocumentPreviewPanel
        pane={pane}
        docked={false}
        onAsk={(document) => void askAboutFilesInChat([document])}
        onOpenPreview={setWhole}
      />
      {whole && <FilePreviewDialog target={whole} onClose={() => setWhole(null)} />}
    </section>
  )
}
