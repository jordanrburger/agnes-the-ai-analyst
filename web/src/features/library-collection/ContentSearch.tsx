import { Badge } from '@keboola/design'
import { Search } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { AppLink, ListRow } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import type { CollectionClient } from './api'

const SNIPPET_MAX = 220
const QUERY_MAX = 2000

const snippetOf = (text: string): string => {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length <= SNIPPET_MAX ? flat : `${flat.slice(0, SNIPPET_MAX).trim()}…`
}

export interface ContentSearchProps {
  client: CollectionClient
  collectionId: string
  slug: string
  q: string
}

export const ContentSearch = ({ client, collectionId, slug, q }: ContentSearchProps) => {
  const tooLong = Array.from(q).length > QUERY_MAX
  const query = useQuery({
    queryKey: ['library-collection', 'contents', collectionId, q],
    queryFn: () => client.searchContents(collectionId, q),
    enabled: !tooLong,
    retry: false,
    meta: { errorShownInline: true },
  })
  return (
    <section aria-labelledby="content-search-title" className="tw:flex tw:flex-col tw:gap-2">
      <h3
        id="content-search-title"
        className="tw:m-0 tw:flex tw:items-center tw:gap-1.5 tw:text-sm tw:font-semibold"
      >
        <Search aria-hidden size={14} />
        In the documents
      </h3>
      <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
        Matches whole words inside file CONTENTS — not the same as the file-name search above, which
        matches any substring. There is no wildcard, so “smlou” will not find “smlouva”.
      </p>
      <div aria-live="polite">
        {tooLong ? (
          <StateView
            state="failed"
            message="Shorten your query to 2,000 characters to search inside documents."
          />
        ) : query.isPending ? (
          <StateView state="loading" message="Searching document contents…" />
        ) : query.isError ? (
          <StateView
            state="failed"
            message="Could not search inside documents right now. Try again in a moment."
          />
        ) : query.data.hits.length === 0 ? (
          <StateView
            state="empty"
            message={`No document contents matched “${q}”.`}
            hint={query.data.hint}
          />
        ) : (
          <>
            {query.data.lexicalOnly && (
              <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
                Word-match only for this search (semantic ranking is not installed).
              </p>
            )}
            {query.data.hits.map((hit, index) => (
              <ListRow
                key={`${hit.fileId ?? hit.filename}-${index}`}
                interactive={false}
                title={
                  hit.fileId ? (
                    <AppLink
                      href={`/library/${encodeURIComponent(slug)}/f/${encodeURIComponent(hit.fileId)}`}
                    >
                      {hit.filename}
                    </AppLink>
                  ) : (
                    hit.filename
                  )
                }
                sub={snippetOf(hit.text) || undefined}
                trailing={
                  hit.nameMatch ? <Badge color="gray-inverse">name match</Badge> : undefined
                }
              />
            ))}
          </>
        )}
      </div>
    </section>
  )
}
