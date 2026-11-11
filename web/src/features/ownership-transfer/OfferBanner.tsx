import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { personName, type OwnershipOffer } from './api'
import { settledText, useOfferDecision } from './useOfferDecision'

export interface OfferBannerProps {
  api: ApiClient
  artifactId: string
  offer: OwnershipOffer
}

export function OfferBanner({ api, artifactId, offer }: OfferBannerProps) {
  const decision = useOfferDecision(api, artifactId)
  if (decision.settled) {
    return (
      <Note tone="neutral" role="status">
        {settledText(decision.settled)}
      </Note>
    )
  }
  if (offer.status !== 'pending') return null
  const act = (kind: 'accept' | 'decline') => {
    if (decision.pending) return
    decision.decide(offer.id, kind)
  }
  return (
    <Note
      tone="neutral"
      role="status"
      heading={`${personName(offer.from_user)} offers you ownership of this artifact`}
      actions={[
        {
          label: decision.pending && decision.decision === 'accept' ? 'Accepting…' : 'Accept',
          onClick: () => act('accept'),
        },
        { label: 'Decline', onClick: () => act('decline') },
      ]}
    >
      {offer.message ? <p className="tw:m-0 tw:whitespace-pre-wrap">{offer.message}</p> : null}
      <p className="tw:m-0">
        You take the artifact as it is when you accept. The current owner stays on as an Editor.
      </p>
      {decision.error && (
        <p role="alert" className="tw:m-0">
          {decision.error}
        </p>
      )}
    </Note>
  )
}
