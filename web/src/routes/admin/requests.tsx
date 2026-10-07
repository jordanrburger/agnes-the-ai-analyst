import { createFileRoute, useLocation } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useAppToast } from '../../components/Toaster'
import { IndexPage, Note, StateView } from '../../patterns'
import { adminAgentsApi } from '../../features/admin-agents/api'
import { AgentPanel } from '../../features/admin-agents/AgentPanel'
import { useShareDecisions } from '../../features/admin-agents/decisions'
import { formatDay } from '../../features/admin-agents/format'
import { adminRequestsApi } from '../../features/admin-requests/api'
import {
  RequestCard,
  requestsByAgent,
  shareRequestsOldestFirst,
} from '../../features/admin-requests/RequestCard'
import type { RequestTypeSummary } from '../../features/admin-requests/types'

const SUBTITLE =
  'Everything waiting for an admin decision. Items leave this list once someone decides.'

// Shares the agents inventory's key prefix, so a decision made here (or in the
// side panel) refreshes the agents list, this queue and the type counts at once.
const QUERY_KEY = ['admin-agents'] as const
const SUMMARY_KEY = [...QUERY_KEY, 'requests-summary'] as const

const AGENT_SHARE_TYPE = 'agent_share'
const AGENT_SHARE_KEY = 'agent_share_requests'

function validateSearch(raw: Record<string, unknown>): { type?: typeof AGENT_SHARE_TYPE } {
  return raw.type === AGENT_SHARE_TYPE ? { type: AGENT_SHARE_TYPE } : {}
}

export const Route = createFileRoute('/admin/requests')({
  validateSearch,
  component: AdminRequestsRoute,
})

function SectionHead({ title }: { title: string }) {
  return (
    <div className="apg-sechead">
      <h2 className="apg-sechead__title">{title}</h2>
    </div>
  )
}

function OtherRequestRow({ type }: { type: RequestTypeSummary }) {
  const oldest = formatDay(type.oldest_at)
  return (
    <li className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-1 tw:rounded-md tw:border tw:border-border tw:bg-card tw:px-4 tw:py-3">
      <span className="tw:font-medium">{type.label}</span>
      <span className="tw:text-sm tw:text-muted-foreground">
        {type.count}
        {oldest ? ` · oldest ${oldest}` : ''}
      </span>
      <a
        className="tw:ml-auto tw:text-sm tw:font-medium"
        href={type.href}
        aria-label={`Review ${type.label}`}
      >
        Review
      </a>
    </li>
  )
}

function AdminRequestsRoute() {
  const { api } = Route.useRouteContext()
  const agentsClient = useMemo(() => adminAgentsApi(api), [api])
  const requestsClient = useMemo(() => adminRequestsApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const { type } = Route.useSearch()
  const { hash } = useLocation()
  const targetId = hash.startsWith('request-') ? hash.slice('request-'.length) : ''
  const [openId, setOpenId] = useState<string | null>(null)

  const agents = useQuery({ queryKey: QUERY_KEY, queryFn: agentsClient.list })
  const summary = useQuery({ queryKey: SUMMARY_KEY, queryFn: requestsClient.summary })
  const history = useQuery({
    queryKey: [...QUERY_KEY, 'history', openId],
    queryFn: () => agentsClient.history(openId ?? ''),
    enabled: openId !== null,
  })

  const decisions = useShareDecisions({
    client: agentsClient,
    queryClient,
    queryKey: QUERY_KEY,
    toast,
  })

  const requests = useMemo(() => shareRequestsOldestFirst(agents.data?.rows ?? []), [agents.data])
  const groups = useMemo(() => requestsByAgent(requests), [requests])
  const others = useMemo(
    () => (summary.data?.types ?? []).filter((t) => t.key !== AGENT_SHARE_KEY),
    [summary.data],
  )
  const openRow = openId ? (agents.data?.rows.find((r) => r.id === openId) ?? null) : null

  useEffect(() => {
    if (!targetId || !agents.data) return
    document.getElementById(`request-${targetId}`)?.scrollIntoView?.({ block: 'center' })
  }, [targetId, agents.data])

  const unreadable = agents.data?.pending_total === null
  const showOthers = type !== AGENT_SHARE_TYPE
  const loading = agents.isPending || summary.isPending
  const nothingWaits =
    !loading &&
    !agents.isError &&
    !summary.isError &&
    !unreadable &&
    requests.length === 0 &&
    others.length === 0

  const notice = unreadable ? (
    <Note tone="warn" id="adm-req-unreadable">
      Agent share requests couldn’t be loaded, so they aren’t shown. Reload to try again.
    </Note>
  ) : type === AGENT_SHARE_TYPE ? (
    <Note
      tone="neutral"
      id="adm-req-filtered"
      action={{ label: 'Show all requests', href: '/admin/requests', variant: 'secondary' }}
    >
      Showing agent shares only.
    </Note>
  ) : undefined

  let body
  if (loading) {
    body = <StateView state="loading" message="Loading requests…" />
  } else if (nothingWaits) {
    body = <StateView state="empty" message="Nothing is waiting for you." />
  } else {
    body = (
      <>
        {agents.isError && (
          <StateView state="failed" message={`Failed to load: ${agents.error.message}`} />
        )}
        {requests.length > 0 && (
          <section className="index-section" aria-label="Agent shares">
            <SectionHead title={`Agent shares (${requests.length})`} />
            <div className="tw:flex tw:flex-col tw:gap-3">
              {groups.map((group) => (
                <RequestCard
                  key={group.row.id}
                  group={group}
                  actions={decisions.actions}
                  highlightedId={targetId}
                  onOpen={(row) => setOpenId(row.id)}
                />
              ))}
            </div>
          </section>
        )}
        {showOthers && summary.isError && (
          <StateView state="failed" message={`Failed to load: ${summary.error.message}`} />
        )}
        {showOthers && others.length > 0 && (
          <section className="index-section" aria-label="Other requests">
            <SectionHead title="Other requests" />
            <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
              {others.map((t) => (
                <OtherRequestRow key={t.key} type={t} />
              ))}
            </ul>
          </section>
        )}
      </>
    )
  }

  return (
    <IndexPage
      header={{ eyebrow: 'Admin', title: 'Requests', subtitle: SUBTITLE }}
      notice={notice}
      sections={<div className="tw:flex tw:flex-col tw:gap-6">{body}</div>}
    >
      {!openRow && decisions.dialogs}
      <AgentPanel
        row={openRow}
        history={history}
        pending={decisions.actions}
        onClose={() => setOpenId(null)}
        dialogs={openRow ? decisions.dialogs : null}
      />
    </IndexPage>
  )
}
