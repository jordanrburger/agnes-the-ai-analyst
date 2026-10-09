import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useAppToast } from '../components/Toaster'
import { ConfirmAction, ExclusiveFacetFilter, IndexPage, SidePanel } from '../patterns'
import { metricApprovalsApi } from '../features/metric-approvals/api'
import { metricColumns, metricTitle } from '../features/metric-approvals/columns'
import { PanelBody, QUERY_BASE } from '../features/metric-approvals/Panel'
import {
  DEFAULT_OWNER,
  DEFAULT_STATE,
  OWNER_FACET,
  stateFacet,
} from '../features/metric-approvals/state'
import type { MetricApprovalRow, OwnerFacet, StateFacet } from '../features/metric-approvals/types'

const SUBJECT =
  'Approve the calculation behind a metric, so numbers computed from it are marked verified.'

type MetricApprovalsSearch = { metric?: string }

function validateSearch(raw: Record<string, unknown>): MetricApprovalsSearch {
  return typeof raw.metric === 'string' && raw.metric !== '' ? { metric: raw.metric } : {}
}

export const Route = createFileRoute('/metric-approvals')({
  validateSearch,
  component: MetricApprovalsRoute,
})

function MetricApprovalsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => metricApprovalsApi(api), [api])
  const toast = useAppToast()
  const isAdmin = bootstrap.user?.is_admin === true
  const [owner, setOwner] = useState<OwnerFacet>(DEFAULT_OWNER)
  const [state, setState] = useState<StateFacet>(DEFAULT_STATE)
  const [dirty, setDirty] = useState(false)
  const [pending, setPending] = useState<{ id: string | null } | null>(null)
  const { metric: openId } = Route.useSearch()
  const navigate = Route.useNavigate()

  const go = (id: string | null) => {
    void navigate({ search: id ? { metric: id } : {}, replace: true })
  }

  const request = (id: string | null) => {
    if (dirty && id !== openId) setPending({ id })
    else go(id)
  }

  const list = useQuery({
    queryKey: [...QUERY_BASE, 'list', owner, state],
    queryFn: () => client.list(owner, state),
  })

  const rows = list.data
  const openRow = rows?.find((r) => r.metric_id === openId)

  const empty =
    owner === 'mine' && state === 'all' ? (
      <>
        <p>You do not own any metrics.</p>
        <p>An admin assigns metric owners. Switch to All readable to browse every metric.</p>
      </>
    ) : (
      <p>No metrics match these filters.</p>
    )

  return (
    <IndexPage
      header={{ eyebrow: 'Semantic layer', title: 'Metric approvals', subtitle: SUBJECT }}
      filter={
        <>
          <ExclusiveFacetFilter
            facet={OWNER_FACET}
            value={owner}
            onChange={(next) => setOwner(next as OwnerFacet)}
          />
          <ExclusiveFacetFilter
            facet={stateFacet(isAdmin)}
            value={state}
            onChange={(next) => setState(next as StateFacet)}
          />
        </>
      }
      query={{
        data: rows,
        isPending: list.isPending,
        isError: list.isError,
        error: list.error,
      }}
      body={{
        columns: metricColumns((r: MetricApprovalRow) => request(r.metric_id)),
        rowKey: (r: MetricApprovalRow) => r.metric_id,
        onRowActivate: (r: MetricApprovalRow) => request(r.metric_id),
        messages: {
          loading: 'Loading…',
          empty,
          failed: list.error ? 'Failed to load: ' + list.error.message : undefined,
        },
      }}
    >
      <SidePanel
        open={openId !== undefined}
        onOpenChange={(open) => !open && request(null)}
        title={openRow ? metricTitle(openRow) : (openId ?? '')}
        subtitle={openId}
        size="wide"
        lockEscape={pending !== null}
      >
        {openId !== undefined && (
          <PanelBody
            key={openId}
            client={client}
            metricId={openId}
            onDirtyChange={setDirty}
            toast={toast}
          />
        )}
      </SidePanel>
      <ConfirmAction
        open={pending !== null}
        title="Discard unsaved edits?"
        body="This metric has edits that were not approved. Leaving drops them."
        confirmLabel="Discard"
        busy={false}
        onCancel={() => setPending(null)}
        onConfirm={() => {
          const target = pending?.id ?? null
          setPending(null)
          setDirty(false)
          go(target)
        }}
      />
    </IndexPage>
  )
}
