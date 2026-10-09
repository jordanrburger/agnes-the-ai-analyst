import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useAppToast } from '../../components/Toaster'
import type { adminAgentsApi } from '../admin-agents/api'
import { useShareDecisions } from '../admin-agents/decisions'
import type { ShareDecision } from '../admin-agents/types'
import { SHARE_QUERY_KEY, useAgentSharingHistory, useSharePreview } from './api'
import { RequestReview } from './RequestReview'
import { audienceName, type ShareRequest } from './requests'

type Client = ReturnType<typeof adminAgentsApi>

export interface RequestReviewOptions {
  client: Client
  /** The waiting requests the review can open and move between. */
  requests: ShareRequest[]
  /** Called after a request was approved or declined (not on a failed save). */
  onDecided?: (requestId: string, decision: ShareDecision) => void
  /** After a decision, move to the agent's next waiting request (the queue's
      behaviour) instead of closing. Off where the review was opened for one
      specific request, so a second click can't approve a group the admin
      never looked at. */
  advance?: boolean
}

/** The review panel of one share request, with its decisions, for any page
    that lists requests: the Requests tab and the Access page's drawer
    (islands/share-request-review) both render it, so a request reads and is
    decided the same way wherever an admin meets it. */
export function useRequestReview({
  client,
  requests,
  onDecided,
  advance = true,
}: RequestReviewOptions) {
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const [openId, setOpenId] = useState<string | null>(null)
  const open = openId ? (requests.find((r) => r.request.request_id === openId) ?? null) : null
  const history = useAgentSharingHistory(client, open?.row.id ?? null)
  const preview = useSharePreview(client, open?.row.id ?? null, open?.request.group_id)
  // "Show all" on a long preview asks for the untruncated one, for the open request only.
  const [allFor, setAllFor] = useState<string | null>(null)
  const fullPreview = useSharePreview(
    client,
    open && allFor === open.request.request_id ? open.row.id : null,
    open?.request.group_id,
    true,
  )

  // After a decision the review moves to the agent's next waiting request, or closes.
  const requestsRef = useRef(requests)
  requestsRef.current = requests
  const openIdRef = useRef(openId)
  openIdRef.current = openId
  const [notice, setNotice] = useState<string | null>(null)
  useEffect(() => {
    if (!openId) setNotice(null)
  }, [openId])
  // The agent's other waiting requests, when the review moves on after a decision.
  const nextFor = (requestId: string) => {
    if (!advance) return []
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
    // The review moves on to the agent's next request and says so in a strip at its top;
    // a toast would cover the Decline and Approve buttons. With nothing next the review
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

  const others = useMemo(
    () =>
      open
        ? requests.filter(
            (r) => r.row.id === open.row.id && r.request.request_id !== open.request.request_id,
          )
        : [],
    [open, requests],
  )

  const panel = (
    <RequestReview
      item={open}
      others={others}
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
  )

  return {
    openId,
    setOpenId,
    open,
    panel,
    /** Decision dialogs while no review is open (they render inside it otherwise). */
    dialogs: open ? null : decisions.dialogs,
  }
}
