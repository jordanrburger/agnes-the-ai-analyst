import { createFileRoute, useRouter } from '@tanstack/react-router'
import { useState } from 'react'
import { brandNames } from '../../../brand'
import { knowledgeNav } from '../../../features/knowledge/KnowledgeNav'
import { useSets, type SetRow } from '../../../features/brain-score/api'
import { BrainScoreHelp } from '../../../features/brain-score/BrainScoreHelp'
import { NewSetDialog } from '../../../features/brain-score/SetDialogs'
import {
  DeltaChip,
  IndexPage,
  StatusMark,
  TitleCell,
  ViewTabs,
  formatNumber,
  formatUsd,
  momentText,
  pluralize,
  type Column,
} from '../../../patterns'
import { listSearch, useUrlSearchTerm } from '../../../patterns/listState'
import { useValidatedSearch } from '../../../useValidatedSearch'

interface ScoreListSearch {
  archived?: '1'
  q?: string
}

export const Route = createFileRoute('/knowledge/score/')({
  validateSearch: (raw: Record<string, unknown>): ScoreListSearch => {
    const { q } = listSearch(raw)
    return {
      ...(String(raw.archived) === '1' ? { archived: '1' as const } : {}),
      ...(q ? { q } : {}),
    }
  },
  component: BrainScoreListRoute,
})

const setHref = (row: SetRow) => `/knowledge/score/${row.id}`

const listHref = (archived: boolean, term: string) => {
  const params = new URLSearchParams()
  if (archived) params.set('archived', '1')
  if (term) params.set('q', term)
  const query = params.toString()
  return query ? `/knowledge/score?${query}` : '/knowledge/score'
}

function MarkCell({ row }: { row: SetRow }) {
  const { leaks, open_drifts, incomplete } = row.needs_attention
  if (leaks > 0) return <StatusMark tone="failed" label={pluralize(leaks, 'leak')} />
  if (open_drifts > 0)
    return <StatusMark tone="needs-you" label={`${formatNumber(open_drifts)} to confirm`} />
  if (row.last_run_at === null) return <StatusMark tone="scheduled" />
  if (incomplete) return <StatusMark tone="stopped" label="Incomplete" />
  return null
}

function ChangeCell({ row }: { row: SetRow }) {
  if (row.score === null) {
    return row.access ? (
      <span>
        Access {formatNumber(row.access[0] ?? 0)} of {formatNumber(row.access[1] ?? 0)}
      </span>
    ) : (
      <span>—</span>
    )
  }
  if (row.change === null) return <span>—</span>
  if (row.change === 0)
    return <DeltaChip movement="flat" short="=" text="No change since the last run" />
  const up = row.change > 0
  const size = formatNumber(Math.abs(row.change))
  return (
    <DeltaChip
      movement={up ? 'up' : 'down'}
      tone={up ? 'good' : 'bad'}
      short={size}
      text={`${up ? 'Up' : 'Down'} ${size} since the last run`}
    />
  )
}

const columnsFor = (archived: boolean, now: Date): Column<SetRow>[] => [
  {
    id: 'set',
    header: 'Set',
    className: 'tw:w-full',
    cell: (row) => (
      <TitleCell
        href={setHref(row)}
        title={row.title}
        description={`${pluralize(row.question_count, 'question')} · ${pluralize(row.persona_count, 'person', 'people')}`}
      />
    ),
  },
  ...(archived
    ? []
    : [
        {
          id: 'mark',
          header: 'Status',
          cell: (row: SetRow) => <MarkCell row={row} />,
        },
        {
          id: 'score',
          header: 'Score',
          cell: (row: SetRow) => (row.score === null ? '—' : formatNumber(row.score)),
        },
        {
          id: 'change',
          header: 'Since last run',
          cell: (row: SetRow) => <ChangeCell row={row} />,
        },
      ]),
  {
    id: 'last_run',
    header: 'Last run',
    compact: 'hide',
    cell: (row) => (row.last_run_at ? momentText(row.last_run_at, now, { withDay: true }) : '—'),
  },
  {
    id: 'cost',
    header: 'Last run cost',
    compact: 'hide',
    cell: (row) => (row.last_run_cost_usd === null ? '—' : formatUsd(row.last_run_cost_usd)),
  },
]

function BrainScoreListRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const brand = brandNames(bootstrap.instance).full
  const router = useRouter()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const archived = search.archived === '1'
  const { term, setTerm } = useUrlSearchTerm()
  const [creating, setCreating] = useState(false)
  const query = useSets(api, archived)
  const now = new Date()
  const pick = (id: string) =>
    void navigate({
      search: (prev) => ({
        ...(id === 'archived' ? { archived: '1' as const } : {}),
        ...(prev.q ? { q: prev.q } : {}),
      }),
      replace: true,
    })

  return (
    <IndexPage
      header={{
        title: 'Brain Score',
        subtitle: `How well ${brand} answers questions with known answers, as real people would ask them.`,
        help: <BrainScoreHelp brand={brand} />,
      }}
      nav={knowledgeNav(api, bootstrap)}
      primaryAction={{ label: 'New set', onClick: () => setCreating(true) }}
      views={
        <ViewTabs
          views={[
            { id: 'active', label: 'Active', href: listHref(false, term) },
            { id: 'archived', label: 'Archived', href: listHref(true, term) },
          ]}
          activeId={archived ? 'archived' : 'active'}
          onSelect={pick}
        />
      }
      query={query}
      search={{
        label: 'Search sets',
        value: term,
        onChange: setTerm,
        searchText: (row: SetRow) => row.title,
      }}
      body={{
        columns: columnsFor(archived, now),
        rowKey: (row: SetRow) => row.id,
        onRowActivate: (row: SetRow) => void router.navigate({ href: setHref(row) }),
        ...(archived ? { emptyAction: null } : {}),
        messages: {
          loading: 'Loading sets',
          empty: archived
            ? { title: 'No archived sets', message: 'Archived sets show here.' }
            : {
                title: 'No question sets yet',
                message: `A set is a list of questions with the answers you expect, and the people ${brand} should answer them as. Each run gives one score and says why each miss happened.`,
              },
        },
      }}
    >
      <NewSetDialog api={api} open={creating} onClose={() => setCreating(false)} />
    </IndexPage>
  )
}
