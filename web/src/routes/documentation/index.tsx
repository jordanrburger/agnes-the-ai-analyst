import { AppLink } from '../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { IndexPage, IndexSection, StateView, type QueryLike } from '../../patterns'
import { documentationApi } from '../../features/documentation/api'
import { SearchForm } from '../../features/documentation/SearchForm'
import { docCard } from '../../features/documentation/columns'
import { groupBySection } from '../../features/documentation/sections'
import { handoff } from '../__root'
import type { DocumentationEntry } from '../../features/documentation/types'
import { pluralize } from '../../patterns/pluralize'

type DocumentationSearch = { q?: string }

function validateSearch(raw: Record<string, unknown>): DocumentationSearch {
  return typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}
}

export const Route = createFileRoute('/documentation/')({
  validateSearch,
  component: DocumentationRoute,
})

const rowKey = (page: DocumentationEntry) => page.slug

function resultsTitle(count: number, term: string): string {
  return `${pluralize(count, 'result')} for “${term}”`
}

function openPage(page: DocumentationEntry) {
  handoff.go(`/documentation/${page.slug}`)
}

function NothingMatched({ brandShort }: { brandShort: string }) {
  return (
    <>
      Try fewer or different words, or <AppLink href="/documentation">browse every page</AppLink>.
      You can also ask {brandShort} in <AppLink href="/chat">chat</AppLink>; it reads these same
      pages.
    </>
  )
}

function SearchResults({
  query,
  term,
  brandShort,
}: {
  query: QueryLike<DocumentationEntry[]>
  term: string
  brandShort: string
}) {
  return (
    <IndexSection
      title={resultsTitle(query.data?.length ?? 0, term)}
      query={query}
      empty={
        <StateView
          state="nothing_found"
          size="page"
          title="Nothing matched"
          message={<NothingMatched brandShort={brandShort} />}
        />
      }
      body={{
        columns: [],
        rowKey,
        messages: {
          loading: 'Searching…',
          empty: <NothingMatched brandShort={brandShort} />,
          failed:
            query.error instanceof Error
              ? `Failed to load: ${query.error.message}`
              : 'Failed to load.',
        },
        view: 'cards',
        card: docCard,
        onRowActivate: openPage,
      }}
    />
  )
}

function BrowseSections({ query }: { query: QueryLike<DocumentationEntry[]> }) {
  const settled = !query.isPending && !query.isError && (query.data?.length ?? 0) > 0
  if (!settled) {
    return (
      <IndexSection
        title="Documentation"
        query={query}
        body={{
          columns: [],
          rowKey,
          messages: {
            loading: 'Loading documentation…',
            empty: 'No documentation pages are available on this instance.',
            failed:
              query.error instanceof Error
                ? `Failed to load: ${query.error.message}`
                : 'Failed to load.',
          },
          view: 'cards',
          card: docCard,
          onRowActivate: openPage,
        }}
      />
    )
  }
  return (
    <>
      {groupBySection(query.data ?? []).map(([section, pages]) => (
        <IndexSection
          key={section}
          title={section}
          query={{ data: pages, isPending: false, isError: false }}
          body={{
            columns: [],
            rowKey,
            messages: { loading: '', empty: '' },
            view: 'cards',
            card: docCard,
            onRowActivate: openPage,
          }}
        />
      ))}
    </>
  )
}

const MAX_QUERY_LENGTH = 200

function normalizeQuery(value: string): string {
  return value.trim().slice(0, MAX_QUERY_LENGTH)
}

function DocumentationRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => documentationApi(api), [api])
  const navigate = Route.useNavigate()
  const { q: initialQuery } = Route.useSearch()
  const [term, setTerm] = useState(normalizeQuery(initialQuery ?? ''))
  const [submitted, setSubmitted] = useState(normalizeQuery(initialQuery ?? ''))
  const q = useQuery({
    queryKey: ['documentation', submitted],
    queryFn: () => client.list(submitted || undefined),
  })
  const query: QueryLike<DocumentationEntry[]> = {
    data: q.data?.pages,
    isPending: q.isPending,
    isError: q.isError,
    error: q.error,
  }
  const brandShort = bootstrap.instance.brand_short ?? bootstrap.instance.brand
  const submit = () => {
    const normalized = normalizeQuery(term)
    setSubmitted(normalized)
    void navigate({
      resetScroll: false,
      search: normalized ? { q: normalized } : {},
      replace: true,
    })
  }

  return (
    <IndexPage
      header={{
        eyebrow: 'Help',
        title: 'Documentation',
        subtitle: `How to get the most out of ${brandShort} — guides, best practices and answers to common questions.`,
      }}
      intro={<SearchForm value={term} onValueChange={setTerm} onSubmit={submit} />}
      sections={
        submitted ? (
          <SearchResults query={query} term={submitted} brandShort={brandShort} />
        ) : (
          <BrowseSections query={query} />
        )
      }
    />
  )
}
