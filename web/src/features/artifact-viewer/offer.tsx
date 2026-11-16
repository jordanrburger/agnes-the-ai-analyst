import type { NoteItem } from '../../patterns'
import { personName, type OwnershipOffer } from '../ownership-transfer/api'
import { settledText, type OfferDecision } from '../ownership-transfer/useOfferDecision'

export interface OfferAnswer {
  settled: OwnershipOffer | null
  pending: boolean
  decision?: OfferDecision
  error?: string
  decide: (transferId: string, decision: OfferDecision) => void
}

export function offerItems(
  offer: OwnershipOffer | null | undefined,
  owner: boolean,
  answer: OfferAnswer,
): NoteItem[] {
  const pending = !owner && !!offer && offer.status === 'pending' ? offer : null
  const settled = answer.settled
  if (settled && (!pending || pending.id === settled.id))
    return [{ id: 'offer', tone: 'neutral', title: settledText(settled) }]
  if (!pending) return []
  const act = (kind: OfferDecision) => {
    if (!answer.pending) answer.decide(pending.id, kind)
  }
  const busy = (kind: OfferDecision) => answer.pending && answer.decision === kind
  const items: NoteItem[] = [
    {
      id: 'offer',
      tone: 'neutral',
      title: `${personName(pending.from_user)} offers you ownership of this artifact`,
      detail: (
        <>
          {pending.message ? (
            <span className="tw:whitespace-pre-wrap">{pending.message} </span>
          ) : null}
          You take the artifact as it is when you accept. The current owner stays on as an Editor.
        </>
      ),
      action: { label: busy('accept') ? 'Accepting…' : 'Accept', onClick: () => act('accept') },
      secondary: {
        label: busy('decline') ? 'Declining…' : 'Decline',
        onClick: () => act('decline'),
      },
    },
  ]
  if (answer.error && !settled)
    items.push({ id: 'offer-error', tone: 'danger', title: answer.error })
  return items
}
