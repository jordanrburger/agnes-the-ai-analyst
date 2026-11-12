import { createFileRoute } from '@tanstack/react-router'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import { BulkBar, IndexPage, LoadMore, SectionTabs, ViewTabs } from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import { BulkApproveDialog } from '../../../features/improvement/BulkApproveDialog'
import { hasSemanticTarget, hasSkillTarget } from '../../../features/improvement/bulk'
import { ApproveProposalDialog } from '../../../features/improvement/ApproveProposalDialog'
import { withItemsInvolved } from '../../../features/improvement/conflict-columns'
import { DecisionResultDialog } from '../../../features/improvement/DecisionResultDialog'
import { failed, PROPOSAL_NOT_OPEN } from '../../../features/improvement/decide'
import { SKILL_NOT_APPLIED } from '../../../features/improvement/format'
import { RejectDialog } from '../../../features/improvement/RejectDialog'
import { UnsharedDomainsNote } from '../../../features/improvement/UnsharedDomainsNote'
import { useProposalDecisions } from '../../../features/improvement/useProposalDecisions'
import {
  fetchFilteredPage,
  fetchProposalsPage,
  firstCursors,
  mergePages,
  reviewKinds,
  statusTotal,
} from '../../../features/improvement/proposalList'
import { reviewFacets } from '../../../features/improvement/review-facets'
import { labelledFacetCounts } from '../../../features/improvement/reviewFilters'
import { ProposalQuickActions } from '../../../features/improvement/ProposalQuickActions'
import { approveHeldBack } from '../../../features/improvement/approveHeldBack'
import {
  fiveTabsOn,
  IMPROVEMENT_PATH,
  improvementTabs,
  isConflictFilter,
  REVIEW_GUIDE_MENU,
  reviewCountsOn,
  topicFindingsOn,
  reviewRoles,
  reviewStatusOn,
  teamHintOn,
} from '../../../features/improvement/paths'
import {
  decidedColumns,
  decidedOrder,
  proposalTitle,
  proposalColumns,
  proposalFacets,
  PROPOSAL_VIEWS,
  type ProposalView,
  waitingColumns,
} from '../../../features/improvement/proposal-columns'
import { waitingDisplay } from '../../../features/improvement/review-display'
import { listSearch, useListState, viewHref } from '../../../patterns/listState'
import {
  queuedProposalHref,
  type ReviewSearch,
  viewSearch,
} from '../../../features/improvement/reviewQueue'
import type { DecisionBody, ProposalSummary } from '../../../features/improvement/types'
import { UnclampedSubtitle } from '../../../features/improvement/UnclampedSubtitle'
import { curatorEmptyText } from '../../../features/improvement/curatorEmpty'

type Dialog =
  | { kind: 'approve-one'; proposal: ProposalSummary }
  | { kind: 'reject-one'; proposal: ProposalSummary }
  | { kind: 'approve-many'; proposals: ProposalSummary[] }
  | { kind: 'reject-many'; proposals: ProposalSummary[] }
  | null

const VIEW_STATUS: Record<ProposalView, 'open' | 'applied' | 'rejected'> = {
  waiting: 'open',
  applied: 'applied',
  rejected: 'rejected',
}

const SKILL_BULK_REASON =
  'Approve a skill proposal from its own page, where you choose the groups that get it.'

const SEMANTIC_BULK_REASON =
  'Semantic-layer edits need a written note each. Approve them one at a time.'

const SUBTITLE =
  'What Agnes learned from conversations and proposes to change in corporate memory or the semantic layer. Each row says what is proposed, why, who receives it, what the checks found and what to do next.'

function validateSearch(raw: Record<string, unknown>): ReviewSearch {
  return { ...listSearch(raw), ...viewSearch(raw) }
}

export const Route = createFileRoute('/admin/improvement/')({
  validateSearch,
  component: ReviewRoute,
})

function ReviewRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const routed = Route.useSearch()
  const search = useMemo(() => validateSearch(routed), [routed])
  const view = search.view ?? 'waiting'
  const update = useCallback(
    (patch: ReviewSearch) =>
      void navigate({
        resetScroll: false,
        search: (prev) => ({ ...prev, ...patch }),
        replace: true,
      }),
    [navigate],
  )
  const { term, setTerm, selection, setSelection } = useListState(search, update)
  const isAdmin = bootstrap.user.is_admin
  const roles = reviewRoles(bootstrap)
  const statusOn = reviewStatusOn(bootstrap)
  const checksLead = bootstrap.switches?.learned_check_results === true

  const serverFilters = reviewCountsOn(bootstrap)
  const status = VIEW_STATUS[view]
  const domains = useQuery({ queryKey: ['improvement', 'domains'], queryFn: client.domains })
  const awaitsDomainNames = serverFilters && (selection.domain?.length ?? 0) > 0 && !domains.data
  const proposals = useInfiniteQuery({
    queryKey: [
      'improvement',
      'proposals',
      'review',
      roles,
      view,
      search.q ?? '',
      serverFilters ? selection : null,
    ],
    queryFn: ({ pageParam }) =>
      serverFilters
        ? fetchFilteredPage(client, roles, status, pageParam, {
            selection,
            domains: domains.data ?? [],
            query: search.q,
          })
        : fetchProposalsPage(client, status, pageParam, search.q),
    initialPageParam: firstCursors(roles),
    getNextPageParam: (last) => last.next ?? undefined,
    enabled: !awaitsDomainNames,
  })
  const audiences = useQuery({ queryKey: ['improvement', 'audiences'], queryFn: client.audiences })
  const decisions = useProposalDecisions(client)
  const [dialog, setDialog] = useState<Dialog>(null)
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())

  const waiting = view === 'waiting'
  const rows = useMemo(() => {
    if (!proposals.data) return undefined
    const merged = mergePages(proposals.data.pages)
    return statusOn && !waiting ? merged.sort(decidedOrder) : merged
  }, [proposals.data, statusOn, waiting])
  const firstPage = proposals.data?.pages[0]
  const counts = firstPage?.counts
  const stateFacet = !statusOn ? 'check' : waiting ? 'status' : 'none'
  const filteredHere = (selection.status?.length ?? 0) > 0
  const total = serverFilters && !filteredHere ? firstPage?.total : undefined
  const narrowed = Boolean(search.q) || Object.keys(selection).length > 0
  const linkFor = (row: ProposalSummary) => queuedProposalHref(row.id, search)
  const open = (row: ProposalSummary) => void navigate({ href: linkFor(row) })
  const knownDomains = domains.data ?? []
  const columns = !statusOn
    ? proposalColumns(
        isAdmin,
        knownDomains,
        linkFor,
        topicFindingsOn(bootstrap),
        teamHintOn(bootstrap),
      )
    : waiting
      ? waitingColumns(
          isAdmin,
          knownDomains,
          linkFor,
          topicFindingsOn(bootstrap),
          teamHintOn(bootstrap),
        )
      : decidedColumns(isAdmin, knownDomains, linkFor)
  const conflictView = fiveTabsOn(bootstrap) && isConflictFilter(search.f)
  const chosen = useMemo(() => rows?.filter((row) => selected.has(row.id)) ?? [], [rows, selected])

  const cancelDialog = () => {
    if (!decisions.busy) setDialog(null)
  }

  const decide = async (
    proposals: ProposalSummary[],
    body: DecisionBody,
    keepOpenOnError: boolean,
  ) => {
    const outcomes = await decisions.run(proposals, body)
    const unresolved = failed(outcomes)
    setSelected(new Set(unresolved.map((outcome) => outcome.proposal.id)))
    const keepOpen =
      keepOpenOnError && unresolved.some((outcome) => outcome.error !== PROPOSAL_NOT_OPEN)
    if (!keepOpen) setDialog(null)
  }

  return (
    <IndexPage
      header={{
        title: 'Improvement',
        subtitle: <UnclampedSubtitle text={SUBTITLE} />,
        menu: REVIEW_GUIDE_MENU,
      }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, IMPROVEMENT_PATH)} />}
      notice={
        waiting && rows ? (
          <UnsharedDomainsNote rows={rows} domains={domains.data ?? []} />
        ) : undefined
      }
      views={
        <ViewTabs
          views={PROPOSAL_VIEWS.map((v) => ({
            id: v.id,
            label: v.label,
            count: counts ? statusTotal(counts, VIEW_STATUS[v.id]) : undefined,
            href: viewHref(IMPROVEMENT_PATH, search, v.id === 'waiting' ? undefined : v.id),
          }))}
          activeId={view}
          onSelect={(id) =>
            void navigate({
              resetScroll: false,
              search: (prev) => ({
                ...prev,
                view: id === 'waiting' ? undefined : (id as ProposalView),
              }),
            })
          }
        />
      }
      search={{
        label: 'Search proposals',
        placeholder: 'Search proposals',
        value: term,
        onChange: setTerm,
        server: true,
      }}
      facets={{
        label: 'Filter proposals',
        list: serverFilters
          ? reviewFacets(
              knownDomains,
              reviewKinds(roles),
              status,
              labelledFacetCounts(firstPage?.facetSources, knownDomains, status),
              stateFacet,
            )
          : proposalFacets(knownDomains, isAdmin, stateFacet),
        selection,
        onChange: setSelection,
        noun: 'proposal',
      }}
      display={statusOn && waiting ? waitingDisplay(search, update) : undefined}
      query={{
        data: rows,
        isPending: proposals.isPending,
        isError: proposals.isError,
        error: proposals.error,
        ...(total !== undefined ? { total, narrowed } : {}),
      }}
      body={{
        columns: conflictView ? withItemsInvolved(columns) : columns,
        rowKey: (row) => row.id,
        onRowActivate: open,
        ...(waiting
          ? {
              pinnedActions: true,
              rowActions: {
                quick: (row: ProposalSummary) => (
                  <ProposalQuickActions
                    proposal={row}
                    domains={knownDomains}
                    onApprove={(proposal) => setDialog({ kind: 'approve-one', proposal })}
                    onReject={(proposal) => setDialog({ kind: 'reject-one', proposal })}
                    statusShown={statusOn}
                    holdApprove={checksLead && approveHeldBack(row)}
                  />
                ),
              },
            }
          : {}),
        selection: waiting
          ? {
              selected,
              onChange: setSelected,
              label: (row) => `Select ${proposalTitle(row, statusOn)}`,
              selectable: (row) => row.can_decide,
            }
          : undefined,
        messages: {
          loading: 'Loading proposals',
          empty:
            view === 'waiting'
              ? (curatorEmptyText(roles, domains.data ?? []) ?? 'Nothing is waiting for review.')
              : 'No proposals here yet.',
          failed: proposals.error ? 'Failed to load: ' + proposals.error.message : undefined,
        },
        footer:
          counts && rows && (!serverFilters || proposals.hasNextPage) ? (
            <LoadMore
              hasMore={proposals.hasNextPage}
              busy={proposals.isFetchingNextPage}
              onLoad={() => void proposals.fetchNextPage()}
              shown={{
                count: rows.length,
                noun: `of ${total ?? statusTotal(counts, status)} proposals`,
              }}
            />
          ) : undefined,
      }}
    >
      {waiting && chosen.length > 0 ? (
        <BulkBar
          count={chosen.length}
          label="Actions for selected proposals"
          busy={decisions.busy}
          onClear={() => setSelected(new Set())}
          actions={[
            {
              label: 'Approve',
              disabled: hasSemanticTarget(chosen) || hasSkillTarget(chosen),
              disabledReason: hasSkillTarget(chosen)
                ? roles.skillApply
                  ? SKILL_BULK_REASON
                  : SKILL_NOT_APPLIED
                : SEMANTIC_BULK_REASON,
              onClick: () => setDialog({ kind: 'approve-many', proposals: chosen }),
            },
            {
              label: 'Reject',
              tone: 'danger',
              onClick: () => setDialog({ kind: 'reject-many', proposals: chosen }),
            },
          ]}
        />
      ) : null}
      {dialog?.kind === 'approve-one' && (
        <ApproveProposalDialog
          open
          proposal={rows?.find((row) => row.id === dialog.proposal.id) ?? dialog.proposal}
          domains={domains.data ?? []}
          audiences={audiences.data ?? []}
          busy={decisions.busy}
          reach={client.reach}
          onCancel={cancelDialog}
          onApprove={(body) => void decide([dialog.proposal], body, true)}
        />
      )}
      {dialog?.kind === 'approve-many' && (
        <BulkApproveDialog
          open
          proposals={dialog.proposals}
          busy={decisions.busy}
          progress={decisions.progress}
          onCancel={cancelDialog}
          onConfirm={() => void decide(dialog.proposals, { decision: 'approve' }, false)}
        />
      )}
      {(dialog?.kind === 'reject-one' || dialog?.kind === 'reject-many') && (
        <RejectDialog
          open
          count={dialog.kind === 'reject-many' ? dialog.proposals.length : 1}
          skill={dialog.kind === 'reject-one' && dialog.proposal.target_kind === 'skill'}
          busy={decisions.busy}
          progress={decisions.progress}
          onCancel={cancelDialog}
          onConfirm={(note) =>
            void decide(
              dialog.kind === 'reject-many' ? dialog.proposals : [dialog.proposal],
              { decision: 'reject', note },
              dialog.kind === 'reject-one',
            )
          }
        />
      )}
      <DecisionResultDialog report={decisions.report} onClose={decisions.closeReport} />
    </IndexPage>
  )
}
