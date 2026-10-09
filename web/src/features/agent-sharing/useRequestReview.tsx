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
  requests: ShareRequest[]
  onDecided?: (requestId: string, decision: ShareDecision) => void
  advance?: boolean
}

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
  const [allFor, setAllFor] = useState<string | null>(null)
  const fullPreview = useSharePreview(
    client,
    open && allFor === open.request.request_id ? open.row.id : null,
    open?.request.group_id,
    true,
  )

  const requestsRef = useRef(requests)
  requestsRef.current = requests
  const openIdRef = useRef(openId)
  openIdRef.current = openId
  const [notice, setNotice] = useState<string | null>(null)
  useEffect(() => {
    if (!openId) setNotice(null)
  }, [openId])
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
      open && advance
        ? requests.filter(
            (r) => r.row.id === open.row.id && r.request.request_id !== open.request.request_id,
          )
        : [],
    [open, advance, requests],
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
    dialogs: open ? null : decisions.dialogs,
  }
}
