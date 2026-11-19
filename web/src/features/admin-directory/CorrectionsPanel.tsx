import { Button, ButtonGroup } from '@keboola/design'
import {
  useMutation,
  useQueryClient,
  type InfiniteData,
  type UseInfiniteQueryResult,
} from '@tanstack/react-query'
import {
  AppLink,
  FactList,
  formatNumber,
  ListRow,
  ListSearch,
  LoadMore,
  matchesAllTerms,
  Note,
  QUICK_FILTER_THRESHOLD,
  SidePanelSection,
  StateView,
  Timestamp,
  type Fact,
} from '../../patterns'
import { useRouter } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { noteHandled } from '../../handledNote'
import type { RouterContext } from '../../router'
import { toast } from '../../patterns/toast'
import {
  personHref,
  personName,
  type CorrectionList,
  type CorrectionOut,
  type PersonRef,
} from '../people/model'
import { PEOPLE_KEY } from '../people/api'
import {
  CORRECTIONS_SEARCH_BOUND,
  correctionsKey,
  decideFailure,
  decideSettled,
  sourcesKey,
  type AdminDirectoryApi,
} from './api'

const FIELD_WORDS: Record<string, string> = {
  manager: 'Reports to',
  unit: 'Unit',
  title: 'Title',
  name: 'Name',
  other: 'Something else',
}

export function fieldWord(field: string): string {
  return FIELD_WORDS[field] ?? field
}

function sourceWords(source: string | null): string | null {
  if (!source) return null
  return source === 'admin' ? 'an admin edit' : `the ${source} import`
}

function Person({ person }: { person: PersonRef }) {
  const name = personName(person)
  return (
    <>
      <AppLink href={personHref(person.email)}>{name}</AppLink>
      {name !== person.email && ` (${person.email})`}
    </>
  )
}

function currentValue(row: CorrectionOut) {
  if (!row.current) return 'Nothing in the directory'
  const from = sourceWords(row.current_source)
  const now = row.current_manager ? <Person person={row.current_manager} /> : row.current
  return from ? (
    <>
      {now}, from {from}
    </>
  ) : (
    now
  )
}

function facts(row: CorrectionOut): Fact[] {
  const list: Fact[] = [
    { label: 'Field', value: fieldWord(row.field) },
    { label: 'Now', value: currentValue(row) },
    {
      label: 'Proposed',
      value: row.proposed_manager ? <Person person={row.proposed_manager} /> : row.proposed,
    },
    {
      label: 'Reported by',
      value: (
        <>
          <AppLink href={personHref(row.reporter.email)}>{personName(row.reporter)}</AppLink>
          {' · '}
          <Timestamp value={row.created_at} />
        </>
      ),
    },
  ]
  if (row.confirmed_by)
    list.push({
      label: 'Confirmed by',
      value: (
        <>
          <Person person={row.confirmed_by} />
          {row.confirmed_at && (
            <>
              {' · '}
              <Timestamp value={row.confirmed_at} />
            </>
          )}
        </>
      ),
    })
  if (row.note) list.push({ label: 'Note', value: row.note })
  return list
}

const REPORTS = { one: 'report', other: 'reports' }

export function correctionText(row: CorrectionOut): string[] {
  return [
    personName(row.about),
    row.about.email,
    personName(row.reporter),
    fieldWord(row.field),
    row.current ?? '',
    row.current_manager ? personName(row.current_manager) : '',
    row.proposed,
    row.proposed_manager ? personName(row.proposed_manager) : '',
    row.note ?? '',
  ]
}

type Decision = { row: CorrectionOut; decision: 'apply' | 'decline' }

function outcome({ row, decision }: Decision): string {
  const who = personName(row.about)
  if (decision === 'decline')
    return `Declined the report about ${who}. The reporter gets an Inbox update.`
  const applied =
    row.field === 'manager'
      ? `${who} now reports to ${row.proposed_manager ? personName(row.proposed_manager) : row.proposed}`
      : `${who}’s ${fieldWord(row.field).toLowerCase()} is now ${row.proposed}`
  return `Applied: ${applied}. A later import does not overwrite it.`
}

export interface CorrectionsPanelProps {
  client: AdminDirectoryApi
  query: UseInfiniteQueryResult<InfiniteData<CorrectionList>>
}

export function CorrectionsPanel({ client, query }: CorrectionsPanelProps) {
  const queryClient = useQueryClient()
  const [term, setTerm] = useState('')
  const searching = term.trim() !== ''
  const { hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage } = query
  const loaded = query.data?.pages.reduce((count, page) => count + page.data.length, 0) ?? 0
  const readsRest =
    searching && hasNextPage && !isFetchNextPageError && loaded < CORRECTIONS_SEARCH_BOUND
  useEffect(() => {
    if (readsRest && !isFetchingNextPage) void fetchNextPage()
  }, [readsRest, isFetchingNextPage, fetchNextPage])
  const router = useRouter({ warn: false }) as ReturnType<typeof useRouter> | undefined
  const inInbox = (router?.options.context as Partial<RouterContext> | undefined)?.embedded === true
  const drop = (id: string) =>
    queryClient.setQueryData<InfiniteData<CorrectionList>>(correctionsKey, (current) =>
      current
        ? {
            ...current,
            pages: current.pages.map((page) => ({
              ...page,
              data: page.data.filter((item) => item.id !== id),
              open_count: Math.max(0, page.open_count - 1),
              total: Math.max(0, page.total - 1),
            })),
          }
        : current,
    )
  const decide = useMutation({
    mutationFn: ({ row, decision }: Decision) => client.decide(row.id, decision),
    meta: { errorShownInline: true },
    onSuccess: (_result, variables) => {
      drop(variables.row.id)
      if (inInbox) noteHandled(outcome(variables))
      else toast.success(outcome(variables))
      void queryClient.invalidateQueries({ queryKey: correctionsKey })
      if (variables.decision === 'apply') {
        void queryClient.invalidateQueries({ queryKey: sourcesKey })
        void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
      }
    },
    onError: (error, { row }) => {
      if (decideSettled(error)) {
        drop(row.id)
        void queryClient.invalidateQueries({ queryKey: correctionsKey })
      }
      toast.error(decideFailure(error))
    },
  })

  if (query.isPending) return <StateView state="loading" message="Loading correction reports…" />
  if (query.isError)
    return (
      <Note tone="danger" actions={[{ label: 'Try again', onClick: () => void query.refetch() }]}>
        The correction reports did not load.
      </Note>
    )
  const items = query.data.pages
    .flatMap((page) => page.data)
    .filter((item) => item.state === 'open')
  const total = query.data.pages[0]?.total ?? items.length
  if (items.length === 0)
    return <StateView state="empty" message="No correction reports wait for a decision." />
  const busy = decide.isPending ? decide.variables?.row.id : undefined
  const shown = searching
    ? items.filter((row) => matchesAllTerms(correctionText(row), term.trim()))
    : items
  const results = () => {
    if (readsRest)
      return (
        <StateView
          state="loading"
          message={`Reading all ${formatNumber(total)} reports to search them…`}
        />
      )
    if (shown.length === 0)
      return <StateView state="nothing_found" message="No correction report matches your search." />
    return null
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      {(total > QUICK_FILTER_THRESHOLD || searching) && (
        <ListSearch count={total} noun={REPORTS} value={term} onChange={setTerm} />
      )}
      {results()}
      {!readsRest &&
        shown.map((row) => (
          <SidePanelSection
            key={row.id}
            title={personName(row.about)}
            description={<AppLink href={personHref(row.about.email)}>{row.about.email}</AppLink>}
          >
            <FactList layout="properties" facts={facts(row)} />
            <ButtonGroup>
              <Button
                type="button"
                size="small"
                disabled={busy === row.id}
                onClick={() => decide.mutate({ row, decision: 'apply' })}
              >
                {busy === row.id && decide.variables?.decision === 'apply' ? 'Applying…' : 'Apply'}
              </Button>
              <Button
                type="button"
                size="small"
                variant="secondary"
                disabled={busy === row.id}
                onClick={() => decide.mutate({ row, decision: 'decline' })}
              >
                {busy === row.id && decide.variables?.decision === 'decline'
                  ? 'Declining…'
                  : 'Decline'}
              </Button>
            </ButtonGroup>
          </SidePanelSection>
        ))}
      {searching ? (
        !readsRest &&
        hasNextPage && (
          <ListRow
            interactive={false}
            muted
            title={`Searched the first ${formatNumber(items.length)} of ${formatNumber(total)} reports.`}
          />
        )
      ) : (
        <LoadMore
          hasMore={query.hasNextPage}
          busy={query.isFetchingNextPage}
          onLoad={() => void query.fetchNextPage()}
          label="Show more reports"
          busyLabel="Loading more reports…"
          shown={{ count: items.length, noun: `of ${String(total)} reports` }}
        />
      )}
    </div>
  )
}
