import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { DecisionOfferBody } from '../chat/DecisionOfferCard'
import { decisionOfferApi, type DecisionOfferEnvelope } from '../chat/decisionOfferApi'
import type { DetailPageProps } from '../../patterns/DetailPage'
import { StateView } from '../../patterns/StateView'

export const SETTLE_COPY = {
  title: 'Settle this',
  section: 'Your answer',
  loading: 'Loading what to settle…',
  gone: 'This is settled already or not for you.',
} as const

export type SettleTarget = { offerId: string } | { itemId: string }

const settleKey = (target: SettleTarget) =>
  'offerId' in target
    ? ['decision-offer', 'settle', target.offerId]
    : ['decision-offer', 'settle-item', target.itemId]

const found = (envelope: DecisionOfferEnvelope): DecisionOfferEnvelope => {
  if (!envelope.offer) throw new ApiError(SETTLE_COPY.gone, 404)
  return envelope
}

export function useSettlePage(
  api: ApiClient,
  target: SettleTarget,
): DetailPageProps<DecisionOfferEnvelope> {
  const client = useMemo(() => decisionOfferApi(api), [api])
  const queryClient = useQueryClient()
  const key = settleKey(target)
  const query = useQuery({
    queryKey: key,
    queryFn: async () =>
      found(
        'offerId' in target
          ? await client.decisionOffer(target.offerId)
          : await client.openDecisionItem(target.itemId),
      ),
    retry: false,
    staleTime: Infinity,
  })
  return {
    query,
    loading: SETTLE_COPY.loading,
    notFound: <StateView state="empty" size="page" titleAs="h1" title={SETTLE_COPY.gone} />,
    header: (envelope) => ({ title: SETTLE_COPY.title, subtitle: envelope.offer?.subject }),
    sections: (envelope) =>
      envelope.offer
        ? [
            {
              id: 'answer',
              title: SETTLE_COPY.section,
              body: (
                <DecisionOfferBody
                  key={envelope.offer.offer_id}
                  offer={envelope.offer}
                  sentTo={envelope.sent_to}
                  client={client}
                  onChange={(next) => {
                    if (next.offer) queryClient.setQueryData(key, next)
                  }}
                />
              ),
            },
          ]
        : [],
  }
}
