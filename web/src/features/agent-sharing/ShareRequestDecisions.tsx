import { useQueryClient } from '@tanstack/react-query'
import { useLocation, useRouteContext } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useAppToast } from '../../components/Toaster'
import { Note, StateView } from '../../patterns'
import { adminAgentsApi } from '../admin-agents/api'
import { useShareDecisions } from '../admin-agents/decisions'
import type { ShareDecision } from '../admin-agents/types'
import {
  SHARE_QUERY_KEY,
  useAgentInventory,
  useAgentSharingHistory,
  useSharePreview,
  useShareRequests,
  type ShareRequestFilter,
} from './api'
import { RequestList } from './RequestList'
import { audienceName } from './requests'
import { RequestReview } from './RequestReview'

function setLinkHash(hash: string) {
  const { pathname, search } = window.location
  if (window.location.hash !== hash)
    window.history.replaceState(window.history.state, '', `${pathname}${search}${hash}`)
}

export interface ShareRequestDecisionsProps extends ShareRequestFilter {
  /** Called after a request was approved or declined (not on a failed save). */
  onDecided?: (requestId: string, decision: ShareDecision) => void
}

/** The admin's list of agent share requests waiting for a decision: one row
    per request, and a review panel where it is approved or declined. A
    `#request-<id>` in the URL opens the review of that request. Must render
    inside the app router (it reads the API client from the root route
    context). */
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
  const { requests } = useShareRequests(inventory.data?.rows, { agentId, requestedBy })
  const open = openId ? (requests.find((r) => r.request.request_id === openId) ?? null) : null
  const history = useAgentSharingHistory(client, open?.row.id ?? null)
  const preview = useSharePreview(client, open?.row.id ?? null, open?.request.group_id)
  const [allFor, setAllFor] = useState<string | null>(null)
  const fullPreview = useSharePreview(
    client,
    open && allFor === open.request.request_id ? open.row.id : null,
    open?.request.group_id,
    true,
  )

  const wasOpen = useRef(false)
  useEffect(() => {
    if (openId) {
      wasOpen.current = true
      setLinkHash(`#request-${openId}`)
    } else if (wasOpen.current) {
      wasOpen.current = false
      setNotice(null)
      setLinkHash('')
    }
  }, [openId])

  // After a decision the review moves to the agent's next waiting request, or closes.
  const requestsRef = useRef(requests)
  requestsRef.current = requests
  const openIdRef = useRef(openId)
  openIdRef.current = openId
  const [notice, setNotice] = useState<string | null>(null)
  // The next waiting request of the agent that is open, if there is one.
  const nextFor = (requestId: string) => {
    const decided = requestsRef.current.find((r) => r.request.request_id === requestId)
    return requestsRef.current.filter(
      (r) => r.row.id === decided?.row.id && r.request.request_id !== requestId,
    )
  }
  const decisions = useShareDecisions({
    client,
    queryClient,
    queryKey: SHARE_QUERY_KEY,
    toast,
    // The drawer moves on to the agent's next request and says so in a strip at its top;
    // a toast would cover the Decline and Approve buttons. With nothing next the drawer
    // closes, and the usual toast confirms.
    quietSuccess: () => !!openIdRef.current && nextFor(openIdRef.current).length > 0,
    onDecided: (requestId, decision) => {
      const decided = requestsRef.current.find((r) => r.request.request_id === requestId)
      const waiting = nextFor(requestId)
      const next = waiting[0]
      if (decided && next) {
        setNotice(
          `${audienceName(decided.request)} ${decision === 'approve' ? 'approved' : 'declined'} · Next for this agent: ${audienceName(next.request)} (${waiting.length} left)`,
        )
      }
      setOpenId(next?.request.request_id ?? null)
      onDecided?.(requestId, decision)
    },
  })

  // A `#request-<id>` link opens that request's review once, when the list is
  // there; a request somebody already decided says so.
  const openedFor = useRef('')
  useEffect(() => {
    if (!targetId || !inventory.data || openedFor.current === targetId) return
    openedFor.current = targetId
    if (requests.some((r) => r.request.request_id === targetId)) setOpenId(targetId)
    else toast('That request was already decided or withdrawn.')
  }, [targetId, inventory.data, requests, toast])

  // The open request left the list (decided elsewhere, withdrawn): close.
  useEffect(() => {
    if (openId && inventory.data && !open) setOpenId(null)
  }, [openId, inventory.data, open])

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
      <RequestList
        items={requests}
        openId={openId}
        onOpen={(item) => setOpenId(item.request.request_id)}
      />
    )
  }

  return (
    <>
      {body}
      {!open && decisions.dialogs}
      <RequestReview
        item={open}
        others={
          open
            ? requests.filter(
                (r) => r.row.id === open.row.id && r.request.request_id !== open.request.request_id,
              )
            : []
        }
        preview={preview}
        fullPreview={fullPreview}
        onShowAll={() => open && setAllFor(open.request.request_id)}
        history={history}
        actions={decisions.actions}
        onSwitch={(item) => {
          setNotice(null)
          setOpenId(item.request.request_id)
        }}
        notice={notice}
        onClose={() => setOpenId(null)}
        dialogs={open ? decisions.dialogs : null}
      />
    </>
  )
}
