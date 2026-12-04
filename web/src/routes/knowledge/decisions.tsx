import { knowledgeNav } from '../../features/knowledge/KnowledgeNav'
import { createFileRoute } from '@tanstack/react-router'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import {
  IndexPage,
  LoadMore,
  ResourceName,
  type Column,
  type FacetSelection,
  type IndexDisplay,
} from '../../patterns'
import { DECISIONS_PAGE_SIZE, decisionsApi } from '../../features/decisions/api'
import { useDecisionActions } from '../../features/decisions/actions'
import {
  canVote,
  useRequestActions,
  useVoteRequest,
} from '../../features/decisions/request-actions'
import {
  decisionRequestsApi,
  listVisibleRequests,
  newRequestPath,
  type RequestScope,
} from '../../features/decisions/requests'
import { holdsDecisionRights, newDecisionPath } from '../../features/decisions/types'
import {
  DecisionsEmptyAction,
  askAboutDecision,
  decisionAside,
  decisionReportTarget,
} from '../../features/knowledge/DecisionBody'
import {
  DECISION_ASK_PLACEHOLDER,
  DECISIONS_FOLDED_BY_DEFAULT,
  DECISION_GROUPINGS,
  DECISION_ORDERINGS,
  STATUS_GROUPING,
  decisionAskSelection,
  decisionAskVocabulary,
  decisionFacets,
  foldedFor,
  fromDecision,
  fromRequest,
  NO_AREA,
  type KnowledgeDecisionRow,
} from '../../features/knowledge/decisionGroups'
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
import { NothingFoundIn } from '../../features/knowledge/NothingFoundIn'
import { useTopicOf, withTopic } from '../../features/knowledge/topicParts'
import { topicItemKey } from '../../features/knowledge/TopicItemPanel'
import { useReportOrAsk } from '../../features/knowledge/ReportOrAsk'
import { knowledgeHeader } from '../../features/knowledge/tabs'
import { useFolded } from '../../features/knowledge/useFolded'
import { useValidatedSearch } from '../../useValidatedSearch'
import { useBrand } from '../../brand'

interface KnowledgeDecisionsSearch {
  q?: string
  sel?: string
}

export const Route = createFileRoute('/knowledge/decisions')({
  validateSearch: (raw: Record<string, unknown>): KnowledgeDecisionsSearch => ({
    ...(typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}),
    ...(typeof raw.sel === 'string' && raw.sel !== '' ? { sel: raw.sel } : {}),
  }),
  component: KnowledgeDecisionsRoute,
})

const columnsFor = (
  onOpen: (row: KnowledgeDecisionRow) => void,
  viewerId: string | null,
): Column<KnowledgeDecisionRow>[] => [
  {
    id: 'name',
    header: 'Decision',
    className: 'tw:w-full',
    cell: (row) => (
      <ResourceName
        kind={row.kind === 'request' ? 'question' : 'flag'}
        tone={row.kind === 'request' ? 'page' : 'collection'}
        title={row.title}
        href={row.href}
        linkProps={openOnPlainClick(row, onOpen)}
        meta={row.excerpt ? <span title={row.excerpt}>{row.excerpt}</span> : undefined}
        detail={<StackedStatus mark={row.mark} />}
      />
    ),
  },
  textColumn(
    'area',
    'Domain',
    (row: KnowledgeDecisionRow) => row.area ?? NO_AREA,
    WIDTH.kind,
    HIDE_BELOW.kind,
  ),
  statusColumn((row: KnowledgeDecisionRow) => row.mark, { tone: 'draft', label: 'Draft' }),
  textColumn(
    'who',
    'Owner',
    (row: KnowledgeDecisionRow) => {
      const name = row.whoId !== null && row.whoId === viewerId ? 'You' : row.who
      return name && row.kind === 'request' ? `Asked by ${name === 'You' ? 'you' : name}` : name
    },
    WIDTH.person,
    HIDE_BELOW.person,
  ),
  updatedColumn((row: KnowledgeDecisionRow) => row.when),
]

const PAST_REQUEST_PAGES = 4
const NONE_FOLDED: ReadonlySet<string> = new Set()

function splitKey(key: string | undefined): { kind: 'decision' | 'request'; id: string } | null {
  if (!key) return null
  const at = key.indexOf(':')
  const kind = key.slice(0, at)
  const id = key.slice(at + 1)
  return (kind === 'decision' || kind === 'request') && id ? { kind, id } : null
}

function KnowledgeDecisionsRoute() {
  const brand = useBrand()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => decisionsApi(api), [api])
  const requestsClient = useMemo(() => decisionRequestsApi(api), [api])
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const [term, setTerm] = useState(search.q ?? '')
  const [selection, setSelection] = useState<FacetSelection>({})
  const [grouping, setGrouping] = useState(STATUS_GROUPING)
  const [ordering, setOrdering] = useState(DECISION_ORDERINGS[0]!.id)
  const [folded, setFolded] = useFolded('decisions', DECISIONS_FOLDED_BY_DEFAULT)

  useEffect(() => {
    setTerm(search.q ?? '')
  }, [search.q])

  useEffect(() => {
    if (term === (search.q ?? '')) return
    const timer = window.setTimeout(() => {
      void navigate({
        resetScroll: false,
        search: (previous) => ({ ...previous, q: term.trim() === '' ? undefined : term.trim() }),
        replace: true,
      })
    }, 250)
    return () => window.clearTimeout(timer)
  }, [term, search.q, navigate])

  const list = useInfiniteQuery({
    queryKey: ['decisions', 'list', 'all', search.q ?? ''],
    queryFn: ({ pageParam }) => client.list({ status: 'all', q: search.q, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) =>
      last.has_more ? pages.length * DECISIONS_PAGE_SIZE : undefined,
  })

  const domainIds = list.data?.pages[0]?.decision_domain_ids
  const rightsKnown = domainIds !== undefined
  const canRecord = holdsDecisionRights(domainIds)
  const scopes: RequestScope[] =
    domainIds === null ? ['mine', 'all'] : canRecord ? ['mine', 'routed'] : ['mine']
  const waitingDecisions = useQuery({
    queryKey: ['decisions', 'list', 'waiting', search.q ?? ''],
    queryFn: () => client.listAll({ status: 'pending', q: search.q }),
  })
  const waitingRequests = useQuery({
    queryKey: ['decision-requests', 'knowledge', 'waiting', scopes, search.q ?? ''],
    queryFn: () => listVisibleRequests(requestsClient, scopes, ['open', 'draft'], search.q),
    enabled: rightsKnown,
  })
  const pastRequests = useQuery({
    queryKey: ['decision-requests', 'knowledge', 'past', scopes, search.q ?? ''],
    queryFn: () =>
      listVisibleRequests(
        requestsClient,
        scopes,
        ['decided', 'declined', 'withdrawn'],
        search.q,
        PAST_REQUEST_PAGES,
      ),
    enabled: rightsKnown,
  })

  const rows = useMemo(() => {
    if (!list.data) return undefined
    const decisions = new Map(
      [...list.data.pages.flatMap((page) => page.items), ...(waitingDecisions.data ?? [])].map(
        (row) => [row.id, row],
      ),
    )
    const requests = new Map(
      [...(waitingRequests.data ?? []), ...(pastRequests.data ?? [])].map((row) => [row.id, row]),
    )
    return [
      ...[...decisions.values()].map((row) => fromDecision(row, bootstrap.user.id)),
      ...[...requests.values()].map((row) => fromRequest(row, bootstrap.user.id)),
    ]
  }, [list.data, waitingDecisions.data, waitingRequests.data, pastRequests.data, bootstrap.user.id])
  const pending =
    list.isPending ||
    waitingDecisions.isPending ||
    (rightsKnown && (waitingRequests.isPending || pastRequests.isPending))
  const requestsFailed = waitingRequests.isError || pastRequests.isError

  const wanted = splitKey(search.sel)
  const found = rows?.find((row) => row.key === search.sel)
  const fetched = useQuery({
    queryKey: [
      wanted?.kind === 'request' ? 'decision-requests' : 'decisions',
      'knowledge',
      'sel',
      search.sel,
    ],
    queryFn: async () =>
      wanted!.kind === 'request'
        ? fromRequest(await requestsClient.detail(wanted!.id), bootstrap.user.id)
        : fromDecision(await client.detail(wanted!.id), bootstrap.user.id),
    enabled: wanted !== null && found === undefined && rows !== undefined && !pending,
    retry: false,
  })
  const selected = found ?? fetched.data

  const select = (key: string | undefined) =>
    void navigate({
      search: (previous) => ({ ...previous, sel: key }),
      replace: key === undefined,
      resetScroll: false,
    })
  const open = (row: KnowledgeDecisionRow) => select(row.key)
  const panelHref = (key: string) => `/knowledge/decisions?sel=${encodeURIComponent(key)}`

  const userId = bootstrap.user.id
  const decisionActions = useDecisionActions(
    client,
    selected?.decision ?? undefined,
    userId,
    'small',
  )
  const requestActions = useRequestActions(requestsClient, selected?.request ?? undefined, {
    size: 'small',
    voteLabel: 'Add your vote',
    userId,
  })
  const voting = useVoteRequest(requestsClient)
  const report = useReportOrAsk(api)
  const topicOf = useTopicOf(api, bootstrap)

  const filtering = term.trim() !== '' || Object.values(selection).some((v) => v.length > 0)
  const display: IndexDisplay<KnowledgeDecisionRow> = {
    grouping: { items: DECISION_GROUPINGS, value: grouping, onChange: setGrouping },
    ordering: { items: DECISION_ORDERINGS, value: ordering, onChange: setOrdering },
    onReset: () => {
      setGrouping(STATUS_GROUPING)
      setOrdering(DECISION_ORDERINGS[0]!.id)
    },
  }

  return (
    <IndexPage
      header={knowledgeHeader('decisions')}
      nav={knowledgeNav(api, bootstrap)}
      chrome="full"
      primaryAction={
        rightsKnown && canRecord
          ? { label: 'Record a decision', href: newDecisionPath() }
          : undefined
      }
      secondaryAction={
        rightsKnown ? { label: 'Ask for a decision', href: newRequestPath() } : undefined
      }
      notice={
        requestsFailed ? (
          <p>Decision requests could not load. Reload the page to try again.</p>
        ) : undefined
      }
      search={{
        label: 'Search decisions',
        placeholder: DECISION_ASK_PLACEHOLDER,
        value: term,
        onChange: setTerm,
        server: true,
      }}
      ask={{
        vocabulary: decisionAskVocabulary(rows ?? []),
        apply: (intent) => {
          setSelection(decisionAskSelection(intent))
          setTerm(intent.text)
        },
      }}
      facets={{
        label: 'Filter decisions',
        list: decisionFacets(rows ?? []),
        selection,
        noun: 'decision',
        onChange: setSelection,
      }}
      display={display}
      aside={withTopic(
        decisionAside({
          row: selected,
          ctx: { api, rows: rows ?? [], viewerId: userId, hrefFor: panelHref },
          actions: selected?.request ? requestActions : decisionActions,
          onClose: () => select(undefined),
          report: report.open,
        }),
        selected?.decision ? topicOf(topicItemKey.decision(selected.decision.id)) : undefined,
      )}
      query={{
        data: pending ? undefined : rows,
        isPending: pending,
        isError: list.isError,
        error: list.error,
      }}
      body={{
        columns: withPanel(columnsFor(open, userId), Boolean(search.sel)),
        rowKey: (row: KnowledgeDecisionRow) => row.key,
        rowActions: {
          menu: (row: KnowledgeDecisionRow) => [
            { label: 'Open', onSelect: () => open(row) },
            { label: 'Open full page', href: row.href },
            { label: `Ask ${brand.full} about it`, onSelect: () => askAboutDecision(row) },
            { label: 'Report or ask', onSelect: () => report.open(decisionReportTarget(row)) },
            ...(row.request && canVote(row.request)
              ? [{ label: 'Add your vote', onSelect: () => voting.vote(row.request!) }]
              : []),
          ],
          label: (row: KnowledgeDecisionRow) => `Actions for ${row.title}`,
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
        emptyAction: <DecisionsEmptyAction canRecord={canRecord} />,
        messages: {
          loading: 'Loading decisions',
          empty: {
            title: 'No decisions yet',
            message: canRecord
              ? 'A decision is a ruling every agent follows. You decide for a domain, so you can record the first one.'
              : 'A decision is a ruling every agent follows. People who decide for a domain record them. Ask for a decision if one is missing.',
          },
          nothingFound: <NothingFoundIn tab="decisions" term={search.q ?? ''} />,
          failed: 'Decisions could not load. Reload the page to try again.',
        },
        footer: (
          <LoadMore
            hasMore={list.hasNextPage}
            busy={list.isFetchingNextPage}
            onLoad={() => void list.fetchNextPage()}
          />
        ),
      }}
    >
      {decisionActions.dialog}
      {requestActions.dialog}
      {voting.dialog}
      {report.dialog}
    </IndexPage>
  )
}
