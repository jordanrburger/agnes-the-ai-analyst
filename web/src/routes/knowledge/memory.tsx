import { knowledgeNav } from '../../features/knowledge/KnowledgeNav'
import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import {
  AppLink,
  IndexPage,
  ResourceName,
  type Column,
  type FacetSelection,
  type IndexDisplay,
} from '../../patterns'
import { itemPath } from '../../features/improvement/paths'
import { MEMORY_QUERY_KEY, knowledgeMemoryApi } from '../../features/knowledge/memory'
import {
  HIDE_BELOW,
  StackedStatus,
  WIDTH,
  openOnPlainClick,
  statusColumn,
  textColumn,
  updatedColumn,
  withPanel,
} from '../../features/knowledge/columns'
import {
  askAboutMemory,
  memoryAside,
  memoryReportTarget,
} from '../../features/knowledge/MemoryBody'
import { NothingFoundIn } from '../../features/knowledge/NothingFoundIn'
import { NewToReview, useCuratorReview } from '../../features/knowledge/curatorReview'
import { useTopicOf, withTopic } from '../../features/knowledge/topicParts'
import { topicItemKey } from '../../features/knowledge/TopicItemPanel'
import { useReportOrAsk } from '../../features/knowledge/ReportOrAsk'
import {
  OpenImprovementLink,
  memoryMenu,
  useMemoryActions,
} from '../../features/knowledge/memoryActions'
import {
  MEMORY_ASK_PLACEHOLDER,
  MEMORY_FOLDED_BY_DEFAULT,
  MEMORY_ORDERINGS,
  NO_AREA,
  STATUS_GROUPING,
  areaHref,
  foldedFor,
  fromMemoryItem,
  memoryAskSelection,
  memoryAskVocabulary,
  memoryFacets,
  memoryGroupings,
  layerOf,
  reachesWord,
  metaLine,
  type KnowledgeMemoryRow,
} from '../../features/knowledge/memoryGroups'
import { knowledgeHeader, knowledgePath } from '../../features/knowledge/tabs'
import { useFolded } from '../../features/knowledge/useFolded'
import { learnedChecksOn } from '../../features/knowledge/learnedChecks'
import { useValidatedSearch } from '../../useValidatedSearch'
import { BrainHomePages } from '../../features/knowledge/brainHomePages'
import { brainHomeOn } from '../../features/knowledge/brainHomeSwitch'
import { pageOpens } from '../../routeGate'
import { useBrand } from '../../brand'

interface KnowledgeMemorySearch {
  q?: string
  sel?: string
  pages_q?: string
}

export const Route = createFileRoute('/knowledge/memory')({
  validateSearch: (raw: Record<string, unknown>): KnowledgeMemorySearch => ({
    ...(typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}),
    ...(typeof raw.sel === 'string' && raw.sel !== '' ? { sel: raw.sel } : {}),
    ...(typeof raw.pages_q === 'string' && raw.pages_q !== '' ? { pages_q: raw.pages_q } : {}),
  }),
  component: KnowledgeMemoryRoute,
})

const NONE_FOLDED: ReadonlySet<string> = new Set()
const panelHref = (itemId: string) => `${knowledgePath('memory')}?sel=${encodeURIComponent(itemId)}`

const columnsFor = (
  onOpen: (row: KnowledgeMemoryRow) => void,
  checks: boolean,
): Column<KnowledgeMemoryRow>[] => [
  {
    id: 'name',
    header: 'Company memory',
    className: 'tw:w-full',
    cell: (row) => {
      const meta = metaLine(row)
      return (
        <ResourceName
          kind="memory"
          tone="memory"
          title={row.title}
          href={panelHref(row.key)}
          linkProps={openOnPlainClick(row, onOpen)}
          meta={meta ? <span title={meta}>{meta}</span> : undefined}
          detail={<StackedStatus mark={row.mark} />}
        />
      )
    },
  },
  textColumn(
    'area',
    'Domain',
    (row: KnowledgeMemoryRow) => row.areas.join(', ') || NO_AREA,
    WIDTH.kind,
    HIDE_BELOW.kind,
  ),
  textColumn(
    'applies',
    reachesWord(checks),
    (row: KnowledgeMemoryRow) => layerOf(row.item),
    WIDTH.kind,
    HIDE_BELOW.updated,
  ),
  statusColumn((row: KnowledgeMemoryRow) => row.mark, null),
  updatedColumn((row: KnowledgeMemoryRow) => row.item.updated_at),
]

function KnowledgeMemoryRoute() {
  const brand = useBrand()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => knowledgeMemoryApi(api), [api])
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const [selection, setSelection] = useState<FacetSelection>({})
  const [grouping, setGrouping] = useState(STATUS_GROUPING)
  const [ordering, setOrdering] = useState(MEMORY_ORDERINGS[0]!.id)
  const [folded, setFolded] = useFolded('memory', MEMORY_FOLDED_BY_DEFAULT)
  const actions = useMemoryActions(api)
  const report = useReportOrAsk(api)
  const topicOf = useTopicOf(api, bootstrap)

  const list = useQuery({ queryKey: MEMORY_QUERY_KEY, queryFn: () => client.list() })
  const role = list.data?.role ?? 'member'
  const reviewer = role !== 'member'
  const review = useCuratorReview(api, reviewer, bootstrap)
  const isAdmin = role === 'admin'
  const checks = learnedChecksOn(bootstrap)
  const rows = useMemo(
    () => list.data?.items.map((item) => fromMemoryItem(item, { checks })),
    [list.data, checks],
  )

  const areaLinks = useMemo(() => {
    const links = new Map<string, string>()
    for (const row of rows ?? []) {
      const href = areaHref(row, isAdmin)
      if (row.area && href && !links.has(row.area)) links.set(row.area, href)
    }
    return links
  }, [rows, isAdmin])
  const groupings = useMemo(
    () =>
      memoryGroupings((area) => {
        const href = areaLinks.get(area)
        return href ? <AppLink href={href}>Open area page</AppLink> : null
      }),
    [areaLinks],
  )

  const select = (key: string | undefined) =>
    void navigate({
      search: (previous) => ({ ...previous, sel: key }),
      replace: key === undefined,
      resetScroll: false,
    })
  const open = (row: KnowledgeMemoryRow) => select(row.key)
  const selected = rows?.find((row) => row.key === search.sel)

  const term = search.q ?? ''
  const filtering = term.trim() !== '' || Object.values(selection).some((v) => v.length > 0)
  const display: IndexDisplay<KnowledgeMemoryRow> = {
    grouping: { items: groupings, value: grouping, onChange: setGrouping },
    ordering: { items: MEMORY_ORDERINGS, value: ordering, onChange: setOrdering },
    onReset: () => {
      setGrouping(STATUS_GROUPING)
      setOrdering(MEMORY_ORDERINGS[0]!.id)
    },
  }

  return (
    <IndexPage
      header={{
        ...knowledgeHeader('memory'),
        subtitle: (
          <>
            What {brand.full} picked up for the company and its groups. What it remembers only for
            you is in <AppLink href="/settings/memory">Settings › My memory</AppLink>.
          </>
        ),
      }}
      secondaryAction={
        brainHomeOn(bootstrap) && pageOpens(bootstrap, '/memory/items')
          ? { label: 'Facts that reach you', href: '/memory/items' }
          : undefined
      }
      nav={knowledgeNav(api, bootstrap)}
      chrome="full"
      intro={
        <BrainHomePages
          api={api}
          bootstrap={bootstrap}
          term={search.pages_q ?? ''}
          onTermChange={(term) =>
            void navigate({
              search: (previous) => ({
                ...previous,
                pages_q: term.trim() === '' ? undefined : term,
              }),
              replace: true,
              resetScroll: false,
            })
          }
        />
      }
      notice={
        <>
          {reviewer ? (
            <NewToReview review={review} itemIds={new Set((rows ?? []).map((r) => r.item.id))} />
          ) : null}
          {list.data?.truncated ? (
            <p>Showing the newest 1,000 items. Older items aren&apos;t listed here.</p>
          ) : null}
        </>
      }
      search={{
        label: 'Search memory',
        placeholder: MEMORY_ASK_PLACEHOLDER,
        value: term,
        onChange: (q) =>
          void navigate({
            search: (previous) => ({ ...previous, q: q.trim() === '' ? undefined : q }),
            replace: true,
            resetScroll: false,
          }),
        searchText: (row: KnowledgeMemoryRow) => row.searchText,
      }}
      ask={{
        vocabulary: memoryAskVocabulary({ checks }),
        apply: (intent) => {
          setSelection(memoryAskSelection(intent))
          void navigate({
            search: (previous) => ({ ...previous, q: intent.text || undefined }),
            replace: true,
            resetScroll: false,
          })
        },
      }}
      facets={{
        label: 'Filter memory',
        list: memoryFacets(rows ?? [], { checks }),
        selection,
        noun: 'memory item',
        onChange: setSelection,
      }}
      display={display}
      aside={withTopic(
        memoryAside({
          row: selected,
          ctx: { api, rows: rows ?? [], isAdmin, reviewer, hrefFor: panelHref, review },
          actions,
          onClose: () => select(undefined),
          report: report.open,
        }),
        selected ? topicOf(topicItemKey.memory(selected.item.id)) : undefined,
      )}
      query={{
        data: rows,
        isPending: list.isPending,
        isError: list.isError,
        error: list.error,
      }}
      body={{
        columns: withPanel(columnsFor(open, checks), Boolean(search.sel)),
        rowKey: (row: KnowledgeMemoryRow) => row.key,
        rowActions: {
          menu: (row: KnowledgeMemoryRow) => [
            { label: 'Open', onSelect: () => open(row) },
            ...(row.item.in_my_areas ? [{ label: 'Open full page', href: itemPath(row.key) }] : []),
            { label: `Ask ${brand.full} about it`, onSelect: () => askAboutMemory(row) },
            ...(row.item.state === 'active'
              ? [{ label: 'Report or ask', onSelect: () => report.open(memoryReportTarget(row)) }]
              : []),
            ...memoryMenu(row, actions),
          ],
          label: (row: KnowledgeMemoryRow) => `Actions for ${row.title}`,
        },
        onRowActivate: open,
        selectedKey: selected?.key ?? search.sel ?? null,
        sharedCells: true,
        hideLoneHeader: true,
        collapsed: filtering
          ? NONE_FOLDED
          : grouping === STATUS_GROUPING
            ? foldedFor(rows ?? [], folded)
            : folded,
        onCollapsedChange: filtering ? () => undefined : setFolded,
        emptyAction: reviewer ? <OpenImprovementLink /> : undefined,
        messages: {
          loading: 'Loading memory',
          empty: reviewer
            ? {
                title: 'No memory yet',
                message: `${brand.full} learns from conversations. Items you approve in Improvement show up here and reach the people you choose.`,
              }
            : {
                title: 'Nothing in Memory reaches you yet',
                message: `Memory is what ${brand.full} has learned about your company. Once a reviewer approves an item for you, it shows up here.`,
              },
          nothingFound: <NothingFoundIn tab="memory" term={search.q ?? ''} />,
          failed: 'Memory could not load. Reload the page to try again.',
        },
      }}
    >
      {actions.dialog}
      {review.dialogs}
      {report.dialog}
    </IndexPage>
  )
}
