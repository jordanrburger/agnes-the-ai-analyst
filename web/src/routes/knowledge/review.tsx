import { createFileRoute } from '@tanstack/react-router'
import { useState } from 'react'
import { IndexPage, ResourceName, type Column, type IndexGrouping } from '../../patterns'
import type { FacetSelection } from '../../patterns/facets'
import { autopilotOn } from '../../features/improvement/autopilot'
import { knowledgeNav } from '../../features/knowledge/KnowledgeNav'
import {
  HELD_GROUP,
  REVIEW_GROUPS,
  useReviewItems,
  type ReviewGroup,
  type ReviewItem,
} from '../../features/knowledge/reviewItems'
import {
  StackedStatus,
  openOnPlainClick,
  statusColumn,
  type ColumnMark,
} from '../../features/knowledge/columns'
import { useBrainHomeReview, type BrainHomeReview } from '../../features/knowledge/brainHomeReview'
import { knowledgeHeader } from '../../features/knowledge/tabs'
import { useUrlSearchTerm } from '../../patterns/listState'

export const Route = createFileRoute('/knowledge/review')({
  component: ReviewRoute,
})

const GLYPH: Record<ReviewGroup, { kind: string; tone: string }> = {
  conflicts: { kind: 'memory', tone: 'memory' },
  decisions: { kind: 'flag', tone: 'collection' },
  questions: { kind: 'question', tone: 'page' },
  definitions: { kind: 'metric', tone: 'metric' },
  learned: { kind: 'memory', tone: 'memory' },
}

const MARK: Record<ReviewItem['mark'], ColumnMark> = {
  conflict: { tone: 'failed', label: 'Conflict' },
  settled: { tone: 'needs-you', label: 'Out of date' },
  you: { tone: 'needs-you', label: 'Waiting on you' },
  question: { tone: 'needs-you', label: 'Open question' },
}

const LABEL = Object.fromEntries(REVIEW_GROUPS.map((g) => [g.id, g.label])) as Record<
  ReviewGroup,
  string
>
const HINT: Record<string, string> = Object.fromEntries([
  ...REVIEW_GROUPS.map((g) => [g.label, g.hint]),
  [HELD_GROUP.label, HELD_GROUP.hint],
])
const ORDER = [...REVIEW_GROUPS.map((g) => g.label), HELD_GROUP.label]
const groupLabel = (group: ReviewGroup) =>
  group === 'learned' && autopilotOn() ? HELD_GROUP.label : LABEL[group]

const GROUPINGS: readonly IndexGrouping<ReviewItem>[] = [
  {
    id: 'type',
    label: 'Type',
    groupOf: (row) => groupLabel(row.group),
    order: ORDER,
    head: (label) => ({ hint: HINT[label] }),
  },
  { id: 'none', label: 'No grouping' },
]

const columnsFor = (brain: BrainHomeReview): Column<ReviewItem>[] => [
  {
    id: 'name',
    header: 'Waiting on you',
    className: 'tw:w-full',
    cell: (row) => (
      <ResourceName
        kind={GLYPH[row.group].kind as never}
        tone={GLYPH[row.group].tone as never}
        title={row.title}
        href={row.href}
        linkProps={brain.opens(row) ? openOnPlainClick(row, brain.open) : undefined}
        meta={row.sub ? <span title={row.sub}>{row.sub}</span> : undefined}
        detail={<StackedStatus mark={MARK[row.mark]} />}
      />
    ),
  },
  statusColumn((row: ReviewItem) => MARK[row.mark], null),
]

function ReviewRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const navigate = Route.useNavigate()
  const { items, pending } = useReviewItems()
  const { term: q, setTerm: setQ } = useUrlSearchTerm()
  const [selection, setSelection] = useState<FacetSelection>({})
  const [grouping, setGrouping] = useState(GROUPINGS[0]!.id)
  const brain = useBrainHomeReview(api, bootstrap, items)

  return (
    <IndexPage
      header={knowledgeHeader('review')}
      nav={knowledgeNav(api, bootstrap)}
      search={{
        label: 'Search what needs you',
        placeholder: 'Search',
        value: q,
        onChange: setQ,
        searchText: (row: ReviewItem) => `${row.title} ${row.sub}`,
      }}
      facets={{
        label: 'Filter what needs you',
        list: [
          { key: 'type', label: 'Type', values: (row) => [groupLabel(row.group)], order: ORDER },
        ],
        selection,
        noun: 'item',
        onChange: setSelection,
      }}
      display={{
        grouping: { items: GROUPINGS, value: grouping, onChange: setGrouping },
        changed: grouping !== GROUPINGS[0]!.id,
        onReset: () => setGrouping(GROUPINGS[0]!.id),
      }}
      aside={brain.aside}
      query={{ data: pending ? undefined : items, isPending: pending, isError: false }}
      body={{
        columns: columnsFor(brain),
        rowKey: (row: ReviewItem) => row.key,
        rowActions: {
          menu: (row: ReviewItem) => [{ label: row.action, href: row.href }],
          label: (row: ReviewItem) => `Actions for ${row.title}`,
        },
        onRowActivate: (row: ReviewItem) => {
          if (!brain.open(row)) void navigate({ href: row.href })
        },
        selectedKey: brain.selectedKey,
        sharedCells: true,
        hideLoneHeader: true,
        messages: {
          loading: 'Gathering what needs you',
          empty: {
            title: 'Nothing is waiting on you',
            message: 'New conflicts, questions and reviews show up here.',
          },
          nothingFound: 'Nothing here matches.',
          failed: 'This list could not load. Reload the page to try again.',
        },
      }}
    >
      {brain.dialogs}
    </IndexPage>
  )
}
