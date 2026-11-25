import { useCallback, useMemo, useState } from 'react'
import type { TranscriptState } from '../chat/model'
import type { ConnectionCard } from './api'
import { loadPicked, savePicked, withPickedState, type PickedCard } from './pickedCards'

const pickedFor = (chatId: string | null) => ({
  chatId,
  cards: chatId ? loadPicked(chatId) : [],
})

export const usePickedConnections = (
  enabled: boolean,
  chatId: string | null,
  state: TranscriptState,
) => {
  const [shown, setShown] = useState<{ chatId: string | null; cards: PickedCard[] }>(() =>
    pickedFor(chatId),
  )
  if (shown.chatId !== chatId) setShown(pickedFor(chatId))
  const add = useCallback((card: ConnectionCard) => {
    const cards = [...loadPicked(card.session_id), { card, at: new Date().toISOString() }]
    savePicked(card.session_id, cards)
    setShown({ chatId: card.session_id, cards })
  }, [])
  const cards = enabled && shown.chatId === chatId ? shown.cards : null
  const merged = useMemo(() => (cards ? withPickedState(state, cards) : state), [state, cards])
  return { add, state: merged, count: cards?.length ?? 0 }
}
