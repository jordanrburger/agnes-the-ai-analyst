import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState, type ChangeEvent, type FormEvent } from 'react'
import { IndexPage, IndexSection, type QueryLike } from '../patterns'
import { documentationApi } from '../features/documentation/api'
import { docCard } from '../features/documentation/columns'
import { groupBySection } from '../features/documentation/sections'
import type { DocumentationEntry } from '../features/documentation/types'

type DocumentationSearch = { q?: string }

function validateSearch(raw: Record<string, unknown>): DocumentationSearch {
  return typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}
}

export const Route = createFileRoute('/documentation')({
  validateSearch,
  component: DocumentationRoute,
})

const rowKey = (page: DocumentationEntry) => page.slug

function resultsTitle(count: number, term: string): string {
  return `${count} result${count === 1 ? '' : 's'} for “${term}”`
}

function NothingMatched({ brandShort }: { brandShort: string }) {
  return (
    <div className="empty-state">
      <p>
        Nothing matched. Try fewer or different words, or{' '}
        <a href="/documentation">browse every page</a>.
      </p>
      <p>
        You can also just ask {brandShort} in <a href="/chat">chat</a> — it reads these same pages.
      </p>
    </div>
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
      empty={<NothingMatched brandShort={brandShort} />}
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
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const normalized = normalizeQuery(term)
    setSubmitted(normalized)
    void navigate({ search: normalized ? { q: normalized } : {}, replace: true })
  }
  const changeTerm = (event: ChangeEvent<HTMLInputElement>) => setTerm(event.target.value)

  return (
    <IndexPage
      header={{
        eyebrow: 'Help',
        title: 'Documentation',
        subtitle: `How to get the most out of ${brandShort} — guides, best practices and answers to common questions.`,
      }}
      intro={
        <form className="docs-search" role="search" onSubmit={submit}>
          <input
            className="search-input"
            type="search"
            aria-label="Search the documentation"
            placeholder="Search the documentation"
            autoComplete="off"
            value={term}
            onChange={changeTerm}
          />
          <button type="submit" className="btn btn-secondary">
            Search
          </button>
        </form>
      }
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
