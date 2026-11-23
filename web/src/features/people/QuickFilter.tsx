import { Button } from '@keboola/design'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  formatNumber,
  ListRow,
  ListSearch,
  LongList,
  matchesAllTerms,
  QUICK_FILTER_THRESHOLD,
  StateView,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import {
  peopleKey,
  searchAll,
  SEARCH_ALL_BOUND,
  type PeopleQuery,
  type PeopleSearchAll,
} from './api'
import type { PeopleSearchRow } from './model'

export interface Noun {
  one: string
  other: string
}

export interface QuickFilterRowsProps<T> {
  rows: readonly T[]
  noun: Noun
  searchText: (row: T) => string | string[]
  nothingFound: string
  initialCount?: number
  children: (visible: T[]) => ReactNode
}

export function QuickFilterRows<T>({
  rows,
  noun,
  searchText,
  nothingFound,
  initialCount,
  children,
}: QuickFilterRowsProps<T>) {
  return (
    <LongList
      rows={[...rows]}
      noun={noun}
      initialCount={initialCount}
      searchFrom={QUICK_FILTER_THRESHOLD}
      matches={(row, term) => matchesAllTerms(searchText(row), term)}
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          <StateView state="nothing_found" message={nothingFound} />
        ) : (
          children(visible)
        )
      }
    </LongList>
  )
}

const SETTLE_MS = 300

export function useSettled(value: string): string {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), SETTLE_MS)
    return () => window.clearTimeout(timer)
  }, [value])
  return settled
}

export type PeopleCollectionQuery = Omit<PeopleQuery, 'q' | 'limit' | 'cursor'>

export interface PeopleSearchRowsProps extends Omit<QuickFilterRowsProps<PeopleSearchRow>, 'rows'> {
  loaded: PeopleSearchAll
  query: PeopleCollectionQuery
  pick: (row: PeopleSearchRow) => boolean
  bound?: number
  urlParam: string
  partialNote: ReactNode
}

export function PeopleSearchRows({ loaded, pick, searchText, ...rest }: PeopleSearchRowsProps) {
  const rows = loaded.items.filter(pick)
  if (loaded.more === 0)
    return (
      <QuickFilterRows
        rows={rows}
        noun={rest.noun}
        searchText={searchText}
        nothingFound={rest.nothingFound}
      >
        {rest.children}
      </QuickFilterRows>
    )
  return <ServerSearchedRows {...rest} pick={pick} rows={rows} reach={rows.length + loaded.more} />
}

function partialMatches(found: PeopleSearchAll): string {
  return `Searched the first ${formatNumber(found.items.length)} of ${formatNumber(found.total)} matches. Add a word to narrow the search.`
}

function ServerSearchedRows({
  rows,
  reach,
  query,
  pick,
  bound = SEARCH_ALL_BOUND,
  urlParam,
  noun,
  nothingFound,
  partialNote,
  children,
}: Omit<PeopleSearchRowsProps, 'loaded' | 'searchText'> & {
  rows: PeopleSearchRow[]
  reach: number
}) {
  const { term, setTerm } = useUrlSearchTerm(urlParam)
  const q = useSettled(term.trim())
  const found = useQuery({
    queryKey: [...peopleKey({ ...query, q }), 'all', bound],
    queryFn: () => searchAll({ ...query, q }, bound),
    enabled: q !== '',
    placeholderData: keepPreviousData,
  })
  const results = () => {
    if (q === '')
      return (
        <>
          {rows.length > 0 && children(rows)}
          {partialNote}
        </>
      )
    if (found.isPending) return <StateView state="loading" message={`Searching ${noun.other}`} />
    if (found.isError)
      return (
        <StateView
          state="failed"
          message={`The search did not finish. ${humanError(found.error)}`}
          action={
            <Button variant="secondary" onClick={() => void found.refetch()}>
              Try again
            </Button>
          }
        />
      )
    const hits = found.data.items.filter(pick)
    const note =
      found.data.more > 0 ? (
        <ListRow interactive={false} muted title={partialMatches(found.data)} />
      ) : null
    if (hits.length === 0 && !note)
      return <StateView state="nothing_found" message={nothingFound} />
    return (
      <>
        {hits.length > 0 && children(hits)}
        {note}
      </>
    )
  }
  return (
    <>
      <ListSearch
        count={reach}
        noun={noun}
        placeholder={`Search ${noun.other}`}
        value={term}
        onChange={setTerm}
      />
      {results()}
    </>
  )
}
