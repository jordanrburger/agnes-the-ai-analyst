import { Button } from '@keboola/design'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { ListRow } from '../../patterns'
import { adminAgentsApi } from '../admin-agents/api'
import { useAgentInventory, useShareRequests } from '../agent-sharing/api'
import { askedText, type ShareRequest } from '../agent-sharing/requests'
import { useRequestReview } from '../agent-sharing/useRequestReview'
import type { OverviewGroup } from './api'

export function useWaitingShares(api: ApiClient, refresh: () => Promise<unknown>) {
  const client = useMemo(() => adminAgentsApi(api), [api])
  const inventory = useAgentInventory(client)
  const { requests } = useShareRequests(inventory.data?.rows, {})
  const review = useRequestReview({
    client,
    requests,
    advance: false,
    onDecided: () => void refresh(),
  })
  const forGroup = (group: Pick<OverviewGroup, 'id' | 'is_everyone'>): ShareRequest[] =>
    requests.filter((r) =>
      group.is_everyone ? r.request.is_everyone : r.request.group_id === group.id,
    )
  return { forGroup, review }
}

export function WaitingList({
  requests,
  onReview,
}: {
  requests: ShareRequest[]
  onReview: (requestId: string) => void
}) {
  const now = Date.now()
  return (
    <>
      {requests.map(({ row, request }) => (
        <ListRow
          key={request.request_id}
          interactive={false}
          title={row.name}
          sub={`Asked by ${request.requested_by_email || row.owner_email || 'its owner'} · ${askedText(request, now)}`}
          action={
            <Button variant="secondary" onClick={() => onReview(request.request_id)}>
              Review
            </Button>
          }
        />
      ))}
    </>
  )
}
