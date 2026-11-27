import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import type { ChatApi, QuestionOffer } from './api'
import type { TranscriptItem } from './model'

export const questionOfferKey = (chatId: string | null) => ['chat', 'question-offer', chatId]

export const lastAnsweredTurn = (items: readonly TranscriptItem[]): string | null => {
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i]
    if (item?.kind !== 'message') continue
    const { message } = item
    if (message.role !== 'assistant') return null
    if (message.streaming || message.agentQuestion || !message.turnId) return null
    return message.turnId
  }
  return null
}

export const useQuestionOffer = ({
  enabled,
  chatId,
  turnInFlight,
  waiting,
  items,
  client,
}: {
  enabled: boolean
  chatId: string | null
  turnInFlight: boolean
  waiting: boolean
  items: readonly TranscriptItem[]
  client: Pick<ChatApi, 'questionOffer' | 'askQuestionOffer'>
}): { offer: QuestionOffer | null; noneFor: string | null } => {
  const queryClient = useQueryClient()
  const on = enabled && chatId !== null
  const offer = useQuery({
    queryKey: questionOfferKey(chatId),
    queryFn: () => client.questionOffer(chatId ?? ''),
    enabled: on,
    retry: false,
    staleTime: Infinity,
    meta: { errorShownInline: true },
  })
  const sawTurn = useRef<{ chatId: string | null; live: boolean }>({ chatId, live: false })
  const asked = useRef<string | null>(null)
  const [none, setNone] = useState<{ chatId: string; turnId: string } | null>(null)
  const finished = lastAnsweredTurn(items)
  useEffect(() => {
    if (sawTurn.current.chatId !== chatId) sawTurn.current = { chatId, live: false }
    if (turnInFlight) sawTurn.current.live = true
    if (!on || chatId === null || turnInFlight || !sawTurn.current.live) return
    if (waiting || !finished || offer.data || asked.current === finished) return
    asked.current = finished
    const id = chatId
    const turnId = finished
    void client
      .askQuestionOffer(id, turnId)
      .then((made) => {
        queryClient.setQueryData(questionOfferKey(id), made)
        return made
      })
      .catch(() => null)
      .then((made) => {
        if (!made) setNone({ chatId: id, turnId })
      })
  }, [on, turnInFlight, waiting, finished, offer.data, chatId, client, queryClient])
  const shown = offer.data
  return {
    offer: on && !turnInFlight && shown && shown.turn_id === finished ? shown : null,
    noneFor: none && none.chatId === chatId ? none.turnId : null,
  }
}
