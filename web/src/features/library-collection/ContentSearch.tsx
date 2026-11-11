import { FileText } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { ListRow } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import type { CollectionClient } from './api'
import { fileHref } from './FileRow'
import type { ContentHit } from './types'

const SNIPPET_MAX = 220
const QUERY_MAX = 2000

const SNIPPET_LEAD = 60

const snippetOf = (text: string, q: string): string => {
  const flat = text
    .replace(/^#+\s*/gm, '')
    .replace(/\s+/g, ' ')
    .trim()
  if (flat.length <= SNIPPET_MAX) return flat
  const words = q.toLowerCase().split(/\s+/).filter(Boolean)
  const lower = flat.toLowerCase()
  const hit = Math.min(...words.map((w) => lower.indexOf(w)).filter((i) => i >= 0), flat.length)
  const start = hit === flat.length || hit < SNIPPET_LEAD ? 0 : hit - SNIPPET_LEAD
  const slice = flat.slice(start, start + SNIPPET_MAX).trim()
  return `${start > 0 ? '…' : ''}${slice}${start + SNIPPET_MAX < flat.length ? '…' : ''}`
}

const contentHits = (hits: ContentHit[], shown: ReadonlySet<string>) =>
  hits.filter((hit) => !hit.nameMatch && !(hit.fileId && shown.has(hit.fileId)))

export interface ContentSearchProps {
  client: CollectionClient
  collectionId: string
  slug: string
  q: string
  shown: ReadonlySet<string>
}

export const ContentSearch = ({ client, collectionId, slug, q, shown }: ContentSearchProps) => {
  const tooLong = Array.from(q).length > QUERY_MAX
  const query = useQuery({
    queryKey: ['library-collection', 'contents', collectionId, q],
    queryFn: () => client.searchContents(collectionId, q),
    enabled: !tooLong,
    retry: false,
    meta: { errorShownInline: true },
  })
  const hits = query.data ? contentHits(query.data.hits, shown) : []
  return (
    <section aria-labelledby="content-search-title" className="tw:flex tw:flex-col tw:gap-2">
      <h3 id="content-search-title" className="tw:m-0 tw:text-sm tw:font-semibold">
        Found inside other files
      </h3>
      <div aria-live="polite">
        {tooLong ? (
          <StateView
            state="failed"
            message="Shorten your search to 2,000 characters to look inside files."
          />
        ) : query.isPending ? (
          <StateView state="loading" message="Searching inside files…" />
        ) : query.isError ? (
          <StateView
            state="failed"
            message="Couldn’t search inside files right now. Try again in a moment."
          />
        ) : hits.length === 0 ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            No other file mentions “{q}”. {query.data.hint}
          </p>
        ) : (
          <ul className="tw:m-0 tw:list-none tw:p-0">
            {hits.map((hit, index) => {
              const row = {
                mark: <FileText aria-hidden size={16} />,
                title: hit.filename,
                sub: snippetOf(hit.text, q) || undefined,
                clamp: 2,
              }
              return (
                <li key={`${hit.fileId ?? hit.filename}-${index}`}>
                  {hit.fileId ? (
                    <ListRow {...row} href={fileHref(slug, hit.fileId)} />
                  ) : (
                    <ListRow {...row} interactive={false} />
                  )}
                </li>
              )
            })}
          </ul>
        )}
      </div>
    </section>
  )
}
