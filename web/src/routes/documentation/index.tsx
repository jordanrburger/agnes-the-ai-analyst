import { AppLink } from '../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { IndexPage, IndexSection, type IndexGroup, type QueryLike } from '../../patterns'
import { listSearch, useUrlSearchTerm } from '../../patterns/listState'
import { documentationApi } from '../../features/documentation/api'
import { docCard } from '../../features/documentation/columns'
import { groupBySection } from '../../features/documentation/sections'
import { handoff } from '../__root'
import type { DocumentationEntry } from '../../features/documentation/types'
import { pluralize } from '../../patterns/pluralize'
import { useValidatedSearch } from '../../useValidatedSearch'

type DocumentationSearch = { q?: string }

function validateSearch(raw: Record<string, unknown>): DocumentationSearch {
  const { q } = listSearch(raw)
  return q ? { q } : {}
}

export const Route = createFileRoute('/documentation/')({
  validateSearch,
  component: DocumentationRoute,
})

const rowKey = (page: DocumentationEntry) => page.slug

function resultsTitle(count: number | undefined, term: string): string {
  return count === undefined
    ? `Results for “${term}”`
    : `${pluralize(count, 'result')} for “${term}”`
}

function openPage(page: DocumentationEntry) {
  handoff.go(`/documentation/${page.slug}`)
}

function NothingMatchedActions({ brandShort }: { brandShort: string }) {
  return (
    <>
      Or ask {brandShort} in <AppLink href="/chat">chat</AppLink>; it reads these same pages.
    </>
  )
}

function sectionGroups(pages: DocumentationEntry[]): IndexGroup<DocumentationEntry>[] {
  return groupBySection(pages).map(([section, rows]) => ({ key: section, label: section, rows }))
}

const MAX_QUERY_LENGTH = 200

function normalizeQuery(value: string): string {
  return value.trim().slice(0, MAX_QUERY_LENGTH)
}

function capTyped(value: string): string {
  return value.trimStart().slice(0, MAX_QUERY_LENGTH)
}

function DocumentationRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => documentationApi(api), [api])
  const { q: routed } = useValidatedSearch(Route)
  const submitted = normalizeQuery(routed ?? '')
  const { term, setTerm } = useUrlSearchTerm()
  const q = useQuery({
    queryKey: ['documentation', submitted],
    queryFn: () => client.list(submitted || undefined),
  })
  const query: QueryLike<DocumentationEntry[]> = {
    data: q.data?.pages,
    isPending: q.isPending,
    isError: q.isError,
    error: q.error,
    refetch: q.refetch,
  }
  const brandShort = bootstrap.instance.brand_short ?? bootstrap.instance.brand
  const failed = q.error instanceof Error ? `Failed to load: ${q.error.message}` : 'Failed to load.'

  return (
    <IndexPage
      header={{
        eyebrow: 'Help',
        title: 'Documentation',
        subtitle: `How to get the most out of ${brandShort} — guides, best practices and answers to common questions.`,
      }}
      sections={
        <IndexSection
          title={submitted ? resultsTitle(query.data?.length, submitted) : 'Documentation'}
          query={query}
          search={{
            label: 'Search the documentation',
            placeholder: 'Search the documentation',
            value: capTyped(term),
            onChange: (next) => setTerm(capTyped(next)),
            server: true,
            fetchedFor: submitted,
          }}
          nothingFound="Nothing matched. Try fewer or different words."
          nothingFoundActions={<NothingMatchedActions brandShort={brandShort} />}
          body={{
            columns: [],
            rowKey,
            groups: submitted ? undefined : sectionGroups,
            messages: {
              loading: submitted ? 'Searching…' : 'Loading documentation…',
              empty: 'No documentation pages are available on this instance.',
              failed,
            },
            view: 'cards',
            card: docCard,
            onRowActivate: openPage,
          }}
        />
      }
    />
  )
}
