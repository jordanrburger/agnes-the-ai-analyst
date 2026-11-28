import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { personName, type OwnershipOffer } from './api'
import { settledText, useOfferDecision } from './useOfferDecision'

export interface OfferBannerProps {
  api: ApiClient
  artifactId: string
  offer: OwnershipOffer | null
  look?: 'page'
}

export function OfferBanner({ api, artifactId, offer, look }: OfferBannerProps) {
  const decision = useOfferDecision(api, artifactId)
  if (decision.settled && (!offer || offer.id === decision.settled.id)) {
    return (
      <Note tone="neutral" role="status">
        {settledText(decision.settled)}
      </Note>
    )
  }
  if (!offer || offer.status !== 'pending') return null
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
        heading={`${personName(offer.from_user)} offers you ownership of ${
          look === 'page' && offer.artifact_title ? offer.artifact_title : 'this artifact'
        }`}
        actions={[
          { label: label('accept'), onClick: () => act('accept') },
          { label: label('decline'), onClick: () => act('decline') },
        ]}
      >
        {look === 'page' ? (
          <>
            {offer.message ? (
              <span className="tw:whitespace-pre-wrap">{`“${offer.message}” `}</span>
            ) : null}
            Nothing changes until you accept.
          </>
        ) : (
          <>
            {offer.message ? (
              <span className="tw:whitespace-pre-wrap">{offer.message} </span>
            ) : null}
            You take the artifact as it is when you accept. The current owner stays on as an Editor.
          </>
        )}
      </Note>
      {decision.error && (
        <Note tone="danger" role="alert">
          {decision.error}
        </Note>
      )}
    </>
  )
}
