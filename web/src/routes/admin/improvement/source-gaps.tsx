import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import {
  BulkBar,
  ConfirmAction,
  IndexPage,
  IndexSection,
  RowActions,
  StateView,
  type FacetSelection,
} from '../../../patterns'
import { toast } from '../../../patterns/toast'
import {
  listSearch,
  useListState,
  type ListSearch,
  termParams,
  useUrlSearchTerm,
} from '../../../patterns/listState'
import { GapDomainDialog } from '../../../features/improvement/GapDomainDialog'
import { NoteField } from '../../../features/improvement/NoteField'
import { PromoteDialog } from '../../../features/improvement/PromoteDialog'
import { improvementApi } from '../../../features/improvement/api'
import {
  CONVERSATION_GAP_COLUMNS,
  openGaps,
  ROUTED_GAP_COLUMNS,
} from '../../../features/improvement/gap-columns'
import { SemanticEditsNote } from '../../../features/improvement/SemanticEditsNote'
import {
  semanticEditLinks,
  semanticEditsFallbackLinks,
} from '../../../features/improvement/semanticEdits'
import {
  curatorRoutingOn,
  REVIEW_GUIDE_MENU,
  proposalPath,
  SOURCE_GAPS_PATH,
} from '../../../features/improvement/paths'
import type {
  PromoteBody,
  ProposalSummary,
  SourceGap,
  SourceGapStatus,
} from '../../../features/improvement/types'
import { UnclampedSubtitle } from '../../../features/improvement/UnclampedSubtitle'
import { humanError } from '../../../api/errorMessages'
import { pluralize } from '../../../patterns/pluralize'
import { ImprovementTabs } from '../../../features/improvement/ImprovementTabs'
import { useValidatedSearch } from '../../../useValidatedSearch'

const SUBTITLE =
  'What conversations showed to be wrong or missing in the data or in what is written down about it.'

const GAP_VIEWS: readonly { id: SourceGapStatus; label: string }[] = [
  { id: 'open', label: 'Open' },
  { id: 'resolved', label: 'Resolved' },
  { id: 'dismissed', label: 'Dismissed' },
]

const STATUS_LABEL: Record<SourceGapStatus, string> = {
  open: 'Open',
  resolved: 'Resolved',
  dismissed: 'Dismissed',
}

const GAP_EMPTY: Record<SourceGapStatus, string> = {
  open: 'No source gap is waiting. Gaps appear here when conversations find something wrong or missing in the data.',
  resolved:
    'No gap was resolved yet. A gap that needs a fix at the source lands here once it is resolved.',
  dismissed: 'No gap was dismissed yet.',
}

type GapSearch = { view?: SourceGapStatus; domain?: string[]; found_q?: string } & ListSearch

function validateSearch(raw: Record<string, unknown>): GapSearch {
  const view = GAP_VIEWS.find((v) => v.id === raw.view)?.id
  const domain = Array.isArray(raw.domain)
    ? raw.domain.filter((d): d is string => typeof d === 'string')
    : typeof raw.domain === 'string'
      ? [raw.domain]
      : []
  return {
    ...listSearch(raw),
    ...termParams(raw, ['found_q']),
    ...(view && view !== 'open' ? { view } : {}),
    ...(domain.length > 0 ? { domain } : {}),
  }
}

export const Route = createFileRoute('/admin/improvement/source-gaps')({
  validateSearch,
  component: SourceGapsRoute,
})

type Promoting = { id: string; proposal: Pick<ProposalSummary, 'statement' | 'domain_ids'> }

function SourceGapsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const search = useValidatedSearch(Route)
  const routed = curatorRoutingOn(bootstrap)
  const view: SourceGapStatus = routed ? (search.view ?? 'open') : 'open'

  const semanticCounts = useQuery({
    queryKey: ['improvement', 'proposals', 'semantic', 'counts'],
    queryFn: async () =>
      (await client.proposalPage({ target_kind: 'semantic_model', limit: 1 })).status_counts ?? {},
  })
  const found = useQuery({
    enabled: !routed,
    queryKey: ['improvement', 'proposals', 'source_gap'],
    queryFn: async (): Promise<ProposalSummary[]> => {
      const [unverified, verified] = await Promise.all([
        client.proposals({ target_kind: 'source_gap', status: 'unverified' }),
        client.proposals({ target_kind: 'source_gap', status: 'verified' }),
      ])
      return [...unverified, ...verified].sort((a, b) =>
        (b.created_at ?? '').localeCompare(a.created_at ?? ''),
      )
    },
  })
  const page = useQuery({
    enabled: routed,
    queryKey: ['improvement', 'source-gaps', view],
    queryFn: () => client.sourceGaps(view),
  })
  const queryClient = useQueryClient()
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['improvement'] })
  const domains = useQuery({ queryKey: ['improvement', 'domains'], queryFn: client.domains })
  const [promoting, setPromoting] = useState<Promoting | null>(null)
  const [domainFor, setDomainFor] = useState<SourceGap | null>(null)
  const [dismissing, setDismissing] = useState<SourceGap | null>(null)
  const [note, setNote] = useState('')
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const promote = useMutation({
    mutationFn: ({ id, body }: { id: string; body: PromoteBody }) => client.promote(id, body),
    onSuccess: () => {
      setPromoting(null)
      toast('Promoted. It now waits in Review.', 'success')
      void refresh()
    },
    onError: (error: Error) => toast(`Could not promote it: ${humanError(error)}`, 'error'),
  })
  const setDomain = useMutation({
    mutationFn: ({ id, domainId }: { id: string; domainId: string | null }) =>
      client.setGapDomain(id, domainId),
    onSuccess: () => {
      setDomainFor(null)
      toast('Domain saved.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not set the domain: ' + humanError(e), 'error'),
  })
  const merge = useMutation({
    mutationFn: (ids: string[]) => client.mergeGaps(ids),
    onSuccess: (merged) => {
      toast(`Merged into one gap backed by ${merged.people} people.`, 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not merge them: ' + humanError(e), 'error'),
  })
  const confirmDomains = useMutation({
    mutationFn: (ids: string[]) => client.confirmGapDomains(ids),
    onSuccess: (confirmed) => {
      setSelected(new Set())
      toast(`Confirmed ${pluralize(confirmed, 'suggested domain')}.`, 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not confirm the domains: ' + humanError(e), 'error'),
  })
  const resolve = useMutation({
    mutationFn: (gap: SourceGap) => client.decide(gap.gap_id, { decision: 'approve' }),
    onSuccess: () => {
      toast('Resolved. It moved to Resolved.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not resolve it: ' + humanError(e), 'error'),
  })
  const dismiss = useMutation({
    mutationFn: ({ gap, text }: { gap: SourceGap; text: string }) =>
      client.decide(gap.gap_id, { decision: 'reject', note: text.trim() || undefined }),
    onSuccess: () => {
      setDismissing(null)
      setNote('')
      toast('Dismissed.', 'success')
      return refresh()
    },
    onError: (e: Error) => toast('Could not dismiss it: ' + humanError(e), 'error'),
  })
  const { term: foundFilter, setTerm: setFoundFilter } = useUrlSearchTerm('found_q')
  const update = useCallback(
    (patch: ListSearch) =>
      void navigate({
        resetScroll: false,
        search: (prev) => ({ ...prev, ...patch }),
        replace: true,
      }),
    [navigate],
  )
  const { term, setTerm } = useListState(search, update)
  const open = (id: string) => void navigate({ to: proposalPath(id) })
  const busy = resolve.isPending || merge.isPending || dismiss.isPending
  const chosen = (page.data?.gaps ?? []).filter((row) => selected.has(row.gap_id))
  const suggested = chosen.filter((row) => row.domain_suggested)
  const selection: FacetSelection = {
    status: [STATUS_LABEL[view]],
    ...(search.domain ? { domain: search.domain } : {}),
  }
  const pickFacets = (next: FacetSelection) => {
    const status = GAP_VIEWS.find((v) => next.status?.includes(v.label))?.id
    const domain = next.domain ?? []
    void navigate({
      resetScroll: false,
      search: (prev) => ({
        ...prev,
        view: status && status !== 'open' ? status : undefined,
        domain: domain.length > 0 ? [...domain] : undefined,
      }),
    })
  }

  return (
    <IndexPage
      header={{
        title: 'Improvement',
        subtitle: <UnclampedSubtitle text={SUBTITLE} />,
        menu: REVIEW_GUIDE_MENU,
      }}
      tabs={<ImprovementTabs api={api} bootstrap={bootstrap} path={SOURCE_GAPS_PATH} />}
      notice={
        semanticCounts.data ? (
          <SemanticEditsNote links={semanticEditLinks(semanticCounts.data)} />
        ) : semanticCounts.isError ? (
          <SemanticEditsNote links={semanticEditsFallbackLinks} />
        ) : undefined
      }
      sections={
        routed ? (
          <IndexSection
            title="Found in conversations"
            query={{ ...page, data: page.data?.gaps }}
            count={{ noun: 'gap' }}
            search={{
              label: 'Search source gaps',
              placeholder: 'Search source gaps',
              value: term,
              onChange: setTerm,
              searchText: (row: SourceGap) => [row.title, row.statement, row.domain?.name ?? ''],
            }}
            facets={{
              label: 'Filter source gaps',
              list: [
                {
                  key: 'status',
                  label: 'Status',
                  single: true,
                  options: GAP_VIEWS.map((v) => v.label),
                  counts: Object.fromEntries(
                    GAP_VIEWS.map((v) => [v.label, page.data?.status_counts?.[v.id] ?? 0]),
                  ),
                  values: (row: SourceGap) => [STATUS_LABEL[row.status]],
                },
                {
                  key: 'domain',
                  label: 'Domain',
                  values: (row: SourceGap) => (row.domain ? [row.domain.name] : []),
                },
              ],
              selection,
              onChange: pickFacets,
            }}
            nothingFound="No source gap matches the search and filters."
            empty={<StateView state="empty" message={GAP_EMPTY[view]} />}
            body={{
              columns: ROUTED_GAP_COLUMNS,
              tableExtraClassName: 'data-table--top',
              rowKey: (row) => row.gap_id,
              onRowActivate: (row) => open(row.gap_id),
              selection:
                view === 'open'
                  ? {
                      selected,
                      onChange: setSelected,
                      label: (row) => `Select ${row.title}`,
                    }
                  : undefined,
              rowActions:
                view === 'open'
                  ? {
                      quick: (row) => (
                        <RowActions
                          actions={[
                            row.gap_kind === 'fix'
                              ? {
                                  label: 'Resolve',
                                  title: 'The source was fixed',
                                  disabled: busy,
                                  onClick: () => resolve.mutate(row),
                                }
                              : {
                                  label: 'Promote',
                                  disabled: promote.isPending,
                                  onClick: () =>
                                    setPromoting({
                                      id: row.gap_id,
                                      proposal: {
                                        statement: row.statement,
                                        domain_ids: row.domain ? [row.domain.domain_id] : [],
                                      },
                                    }),
                                },
                          ]}
                        />
                      ),
                      menu: (row) => [
                        { label: 'Set domain…', onSelect: () => setDomainFor(row) },
                        ...(row.suggested_merges.length > 0
                          ? [
                              {
                                label:
                                  row.suggested_merges.length === 1
                                    ? 'Merge with the similar gap'
                                    : `Merge all ${row.suggested_merges.length + 1} similar gaps`,
                                disabled: busy,
                                onSelect: () =>
                                  merge.mutate([
                                    row.gap_id,
                                    ...row.suggested_merges.map((other) => other.gap_id),
                                  ]),
                              },
                            ]
                          : []),
                        {
                          label: 'Dismiss…',
                          onSelect: () => {
                            setNote('')
                            setDismissing(row)
                          },
                        },
                      ],
                      label: (row) => `Actions for ${row.title}`,
                    }
                  : undefined,
              messages: {
                loading: 'Loading source gaps',
                empty: '',
                failed: page.error ? 'Failed to load: ' + page.error.message : undefined,
              },
            }}
          />
        ) : (
          <IndexSection
            title="Found in conversations"
            query={{ ...found, data: openGaps(found.data) }}
            count={{ noun: 'gap' }}
            search={{
              label: 'Search source gaps',
              placeholder: 'Search source gaps',
              value: foundFilter,
              onChange: setFoundFilter,
              searchText: (row) => [row.title, row.statement],
            }}
            nothingFound="No gap found in conversations matches the filter."
            empty={<StateView state="empty" message="No gap found in conversations is waiting." />}
            body={{
              columns: CONVERSATION_GAP_COLUMNS,
              tableExtraClassName: 'data-table--top',
              rowKey: (row) => row.id,
              onRowActivate: (row) => open(row.id),
              rowActions: (row) =>
                row.gap_kind === 'fix' ? null : (
                  <RowActions
                    actions={[
                      {
                        label: 'Promote',
                        disabled: promote.isPending,
                        onClick: () => setPromoting({ id: row.id, proposal: row }),
                      },
                    ]}
                  />
                ),
              messages: {
                loading: 'Loading gaps found in conversations',
                empty: '',
                failed: found.error ? 'Failed to load: ' + found.error.message : undefined,
              },
            }}
          />
        )
      }
    >
      {routed && chosen.length > 0 ? (
        <BulkBar
          count={chosen.length}
          label="Actions for selected source gaps"
          busy={confirmDomains.isPending || merge.isPending}
          onClear={() => setSelected(new Set())}
          actions={[
            {
              label: 'Confirm suggested domains',
              disabled: suggested.length === 0,
              disabledReason: 'None of the selected gaps has a suggested domain.',
              onClick: () => confirmDomains.mutate(suggested.map((row) => row.gap_id)),
            },
            {
              label: 'Merge into one gap',
              disabled: chosen.length < 2,
              disabledReason: 'Select at least two gaps to merge.',
              onClick: () => {
                merge.mutate(chosen.map((row) => row.gap_id))
                setSelected(new Set())
              },
            },
          ]}
        />
      ) : null}
      {promoting && (
        <PromoteDialog
          open
          proposal={promoting.proposal}
          domains={domains.data ?? []}
          busy={promote.isPending}
          onCancel={() => setPromoting(null)}
          onPromote={(body) => promote.mutate({ id: promoting.id, body })}
        />
      )}
      <GapDomainDialog
        gap={domainFor}
        domains={domains.data ?? []}
        busy={setDomain.isPending}
        onCancel={() => setDomainFor(null)}
        onSave={(domainId) => domainFor && setDomain.mutate({ id: domainFor.gap_id, domainId })}
      />
      <ConfirmAction
        open={dismissing !== null}
        title="Dismiss this source gap?"
        body="It leaves the open list and moves to Dismissed. A conversation that finds it again opens a new gap."
        confirmLabel="Dismiss"
        busyLabel="Dismissing…"
        busy={dismiss.isPending}
        tone="primary"
        onCancel={() => setDismissing(null)}
        onConfirm={() => dismissing && dismiss.mutate({ gap: dismissing, text: note })}
      >
        <NoteField
          id="imp-gap-dismiss-note"
          label="Note (optional)"
          value={note}
          onChange={setNote}
        />
      </ConfirmAction>
    </IndexPage>
  )
}
