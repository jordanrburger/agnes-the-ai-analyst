import { useQueryClient } from '@tanstack/react-query'
import { useLocation, useRouteContext } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useAppToast } from '../../components/Toaster'
import { Note, StateView } from '../../patterns'
import { adminAgentsApi } from '../admin-agents/api'
import { AgentPanel } from '../admin-agents/AgentPanel'
import { useShareDecisions } from '../admin-agents/decisions'
import type { ShareDecision } from '../admin-agents/types'
import {
  SHARE_QUERY_KEY,
  useAgentInventory,
  useAgentSharingHistory,
  useShareRequests,
  type ShareRequestFilter,
} from './api'
import { RequestCard } from './RequestCard'

export interface ShareRequestDecisionsProps extends ShareRequestFilter {
  /** Called after a request was approved or declined (not on a failed save). */
  onDecided?: (requestId: string, decision: ShareDecision) => void
}

/** The admin's list of agent share requests waiting for a decision: one card
    per agent with a row per requested group, Decline / Approve with their
    dialogs and toasts, and the agent side panel. A `#request-<id>` in the URL
    highlights and scrolls to that request. Must render inside the app router
    (it reads the API client from the root route context). */
export function ShareRequestDecisions({
  agentId,
  requestedBy,
  onDecided,
}: ShareRequestDecisionsProps) {
  const { api } = useRouteContext({ from: '__root__' })
  const client = useMemo(() => adminAgentsApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const { hash } = useLocation()
  const targetId = hash.startsWith('request-') ? hash.slice('request-'.length) : ''
  const [openId, setOpenId] = useState<string | null>(null)

  const inventory = useAgentInventory(client)
  const history = useAgentSharingHistory(client, openId)
  const decisions = useShareDecisions({
    client,
    queryClient,
    queryKey: SHARE_QUERY_KEY,
    toast,
    onDecided,
  })
  const { requests, groups } = useShareRequests(inventory.data?.rows, { agentId, requestedBy })
  const openRow = openId ? (inventory.data?.rows.find((r) => r.id === openId) ?? null) : null

  useEffect(() => {
    if (!targetId || !inventory.data) return
    document.getElementById(`request-${targetId}`)?.scrollIntoView?.({ block: 'center' })
  }, [targetId, inventory.data])

  const unreadable = inventory.data?.pending_total === null

  let body
  if (inventory.isPending) {
    body = <StateView state="loading" message="Loading requests…" />
  } else if (inventory.isError) {
    body = <StateView state="failed" message={`Failed to load: ${inventory.error.message}`} />
  } else if (unreadable) {
    body = (
      <Note tone="warn" id="adm-req-unreadable">
        Agent share requests couldn’t be loaded, so they aren’t shown. Reload to try again.
      </Note>
    )
  } else if (requests.length === 0) {
    body = <StateView state="empty" message="Nothing is waiting for you." />
  } else {
    body = (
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
    )
  }

  return (
    <>
      {body}
      {!openRow && decisions.dialogs}
      <AgentPanel
        row={openRow}
        history={history}
        pending={decisions.actions}
        onClose={() => setOpenId(null)}
        dialogs={openRow ? decisions.dialogs : null}
      />
    </>
  )
}
