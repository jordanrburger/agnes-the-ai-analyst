import { Button, Skeleton } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError } from '../../../api/errors'
import { Note, OutcomeView, StateView, Timestamp } from '../../../patterns'
import { TRANSFER_KEYS, ownershipTransferApi, personName } from '../../ownership-transfer/api'
import { settledText, useOfferDecision } from '../../ownership-transfer/useOfferDecision'
import type { NotificationItem } from '../api'
import { InboxMark } from '../InboxMark'
import { Unavailable } from './Unavailable'

export interface OwnershipOfferPanelProps {
  api: ApiClient
  item: NotificationItem
  transferId: string
  now: Date
}

const WRAP_STYLE = { padding: '20px 24px' } as const

const CLOSED_TEXT: Record<string, string> = {
  accepted: 'This offer was accepted.',
  declined: 'This offer was declined.',
  cancelled: 'The owner withdrew this offer.',
  superseded: 'This offer was replaced and is no longer open.',
}

export function OwnershipOfferPanel({ api, item, transferId, now }: OwnershipOfferPanelProps) {
  const client = useMemo(() => ownershipTransferApi(api), [api])
  const offer = useQuery({
    queryKey: TRANSFER_KEYS.offer(transferId),
    queryFn: () => client.get(transferId),
    retry: false,
  })
  const decision = useOfferDecision(api, offer.data?.artifact_id ?? '')
  const mark = (
    <InboxMark
      kind={item.kind}
      targetType={item.target_type}
      size={44}
      classic={{ size: 64, glyph: 28, radius: 16 }}
    />
  )

  if (offer.isPending) {
    return (
      <div role="status" aria-busy="true" aria-label="Loading" style={WRAP_STYLE}>
        <Skeleton height="lg" />
      </div>
    )
  }
  if (offer.isError) {
    const status = offer.error instanceof ApiError ? offer.error.status : 0
    if (status === 403 || status === 404) return <Unavailable />
    return (
      <StateView
        state="failed"
        message="The offer couldn't be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void offer.refetch()}>
            Try again
          </Button>
        }
      />
    )
  }
  const data = decision.settled ?? offer.data
  const title = data.artifact_title || item.title
  if (data.status !== 'pending') {
    return (
      <OutcomeView
        mark={mark}
        title={title}
        description={decision.settled ? settledText(decision.settled) : CLOSED_TEXT[data.status]}
      />
    )
  }
  const busy = (kind: 'accept' | 'decline') => decision.pending && decision.decision === kind
  return (
    <OutcomeView
      mark={mark}
      title={`${personName(data.from_user)} offers you ownership of ${title}`}
      description={
        <>
          Offered <Timestamp value={data.created_at} now={now} />
        </>
      }
      actions={
        <>
          <Button
            variant="primary"
            size="small"
            disabled={decision.pending}
            onClick={() => decision.decide(data.id, 'accept')}
          >
            {busy('accept') ? 'Accepting…' : 'Accept'}
          </Button>
          <Button
            variant="secondary"
            size="small"
            disabled={decision.pending}
            onClick={() => decision.decide(data.id, 'decline')}
          >
            {busy('decline') ? 'Declining…' : 'Decline'}
          </Button>
        </>
      }
      footnote="Nothing changes until you accept. You take the artifact as it is when you accept, and the current owner stays on as an Editor."
    >
      {data.message ? <p className="tw:m-0 tw:whitespace-pre-wrap">{data.message}</p> : null}
      {decision.error && (
        <Note tone="danger" role="alert">
          {decision.error}
        </Note>
      )}
    </OutcomeView>
  )
}
