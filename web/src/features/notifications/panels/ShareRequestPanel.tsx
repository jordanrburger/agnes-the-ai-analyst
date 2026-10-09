import { Button } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import { useAppToast } from '../../../components/Toaster'
import { StateView } from '../../../patterns'
import { InlineSidePanelContext } from '../../../patterns/PaneHost'
import { adminAgentsApi } from '../../admin-agents/api'
import { useShareDecisions } from '../../admin-agents/decisions'
import type { ShareDecision } from '../../admin-agents/types'
import {
  SHARE_QUERY_KEY,
  useAgentInventory,
  useAgentSharingHistory,
  useSharePreview,
  useShareRequests,
} from '../../agent-sharing/api'
import { RequestReview } from '../../agent-sharing/RequestReview'
import { audienceName } from '../../agent-sharing/requests'
import { useMemo } from 'react'
import type { NotificationItem } from '../api'
import { requestsHref } from './panelFor'

export interface ShareRequestPanelProps {
  api: ApiClient
  item: NotificationItem
  requestId: string
  onLeave: (href: string) => void
}

const WRAP_STYLE = { padding: '20px 24px' } as const

interface Decided {
  decision: ShareDecision
  agent: string
  audience: string
}

/** The admin's review of one agent share request, shown as the Inbox pane body:
    the same review the Requests page opens in its drawer, without the drawer. */
export function ShareRequestPanel({ api, item, requestId, onLeave }: ShareRequestPanelProps) {
  const client = useMemo(() => adminAgentsApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const inventory = useAgentInventory(client)
  const { requests } = useShareRequests(inventory.data?.rows, {})
  const open = requests.find((r) => r.request.request_id === requestId) ?? null
  const history = useAgentSharingHistory(client, open?.row.id ?? null)
  const preview = useSharePreview(client, open?.row.id ?? null, open?.request.group_id)
  const [allFor, setAllFor] = useState<string | null>(null)
  const fullPreview = useSharePreview(
    client,
    open && allFor === open.request.request_id ? open.row.id : null,
    open?.request.group_id,
    true,
  )
  const [decided, setDecided] = useState<Decided | null>(null)
  const requestsRef = useRef(requests)
  requestsRef.current = requests
  const decisions = useShareDecisions({
    client,
    queryClient,
    queryKey: SHARE_QUERY_KEY,
    toast,
    onDecided: (id, decision) => {
      const found = requestsRef.current.find((r) => r.request.request_id === id)
      if (found)
        setDecided({ decision, agent: found.row.name, audience: audienceName(found.request) })
    },
  })

  if (decided) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-3" style={WRAP_STYLE} data-testid="share-decided">
        <h2
          className="tw:m-0 tw:text-foreground"
          style={{ fontSize: 20, lineHeight: '28px', fontWeight: 600 }}
        >
          {decided.decision === 'approve'
            ? `Approved · ${decided.audience} can use ${decided.agent}`
            : `Declined · ${decided.audience} does not get ${decided.agent}`}
        </h2>
        <p className="tw:text-sm tw:text-muted-foreground">The owner is notified.</p>
      </div>
    )
  }
  if (inventory.isPending) return <StateView state="loading" message="Loading the request…" />
  if (inventory.isError) {
    return (
      <StateView
        state="failed"
        message="The request couldn't be loaded."
        action={
          <Button size="small" variant="outline" onClick={() => void inventory.refetch()}>
            Try again
          </Button>
        }
      />
    )
  }
  if (!open) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-2" style={WRAP_STYLE}>
        <h2
          className="tw:m-0 tw:text-foreground"
          style={{ fontSize: 20, lineHeight: '28px', fontWeight: 600 }}
        >
          {item.resolution ?? 'Already decided or withdrawn'}
        </h2>
        <p className="tw:text-sm tw:text-muted-foreground">
          This request is no longer waiting for you.
        </p>
      </div>
    )
  }
  return (
    <InlineSidePanelContext.Provider value>
      <RequestReview
        item={open}
        others={requests.filter(
          (r) => r.row.id === open.row.id && r.request.request_id !== open.request.request_id,
        )}
        preview={preview}
        fullPreview={fullPreview}
        onShowAll={() => setAllFor(open.request.request_id)}
        history={history}
        actions={decisions.actions}
        onSwitch={(other) => onLeave(requestsHref(other.request.request_id))}
        onClose={() => undefined}
        dialogs={decisions.dialogs}
      />
    </InlineSidePanelContext.Provider>
  )
}
