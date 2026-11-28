import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import type { DecisionOfferApi, DecisionOfferEnvelope } from './decisionOfferApi'
import type { TranscriptItem } from './model'
import { lastAnsweredTurn } from './useQuestionOffer'

export const lastCleanTurn = (items: readonly TranscriptItem[]): string | null => {
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i]
    if (item?.kind === 'notice' && item.notice.tone === 'error') return null
    if (item?.kind === 'message') {
      if (item.message.stopRequested || item.message.status === 'failed') return null
      return lastAnsweredTurn(items.slice(0, i + 1))
    }
  }
  return null
}

export const decisionOfferKey = (chatId: string | null) => ['chat', 'decision-offer', chatId]

export const useDecisionOffer = ({
  enabled,
  chatId,
  turnInFlight,
  waiting,
  items,
  questionFirst,
  questionNoneFor,
  client,
}: {
  enabled: boolean
  chatId: string | null
  turnInFlight: boolean
  waiting: boolean
  items: readonly TranscriptItem[]
  questionFirst: boolean
  questionNoneFor: string | null
  client: Pick<DecisionOfferApi, 'chatDecisionOffer' | 'askChatDecisionOffer'>
}): DecisionOfferEnvelope | null => {
  const queryClient = useQueryClient()
  const on = enabled && chatId !== null
  const current = useQuery({
    queryKey: decisionOfferKey(chatId),
    queryFn: () => client.chatDecisionOffer(chatId ?? ''),
    enabled: on,
    retry: false,
    staleTime: Infinity,
    meta: { errorShownInline: true },
  })
  const sawTurn = useRef<{ chatId: string | null; live: boolean }>({ chatId, live: false })
  const asked = useRef<string | null>(null)
  const finished = lastCleanTurn(items)
  const latest = lastAnsweredTurn(items)
  const cleared = !questionFirst || (finished !== null && questionNoneFor === finished)
  useEffect(() => {
    if (sawTurn.current.chatId !== chatId) sawTurn.current = { chatId, live: false }
    if (turnInFlight) sawTurn.current.live = true
    if (!on || chatId === null || turnInFlight || !sawTurn.current.live) return
    if (waiting || !finished || !cleared || current.data?.offer || asked.current === finished)
      return
    asked.current = finished
    const id = chatId
    void client
      .askChatDecisionOffer(id, finished)
      .then((made) => queryClient.setQueryData(decisionOfferKey(id), made))
      .catch(() => undefined)
  }, [on, turnInFlight, waiting, finished, cleared, current.data, chatId, client, queryClient])
  const shown = current.data
  const offer = shown?.offer
  const visible = offer && (offer.outcome === null || offer.turn_id === latest)
  return on && !turnInFlight && visible ? shown : null
}
