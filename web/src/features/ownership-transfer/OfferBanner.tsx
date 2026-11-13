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
  const label = (kind: 'accept' | 'decline') =>
    decision.pending && decision.decision === kind
      ? kind === 'accept'
        ? 'Accepting…'
        : 'Declining…'
      : kind === 'accept'
        ? 'Accept'
        : 'Decline'
  return (
    <>
      <Note
        tone="neutral"
        role="status"
        heading={`${personName(offer.from_user)} offers you ownership of this artifact`}
        actions={[
          { label: label('accept'), onClick: () => act('accept') },
          { label: label('decline'), onClick: () => act('decline') },
        ]}
      >
        {offer.message ? <span className="tw:whitespace-pre-wrap">{offer.message} </span> : null}
        You take the artifact as it is when you accept. The current owner stays on as an Editor.
      </Note>
      {decision.error && (
        <Note tone="danger" role="alert">
          {decision.error}
        </Note>
      )}
    </>
  )
}
