import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { CONNECTION_PICK_MESSAGE } from '../agent-conversation/model'
import type { TranscriptState } from '../chat/model'
import type { ConnectionCard } from './api'
import { tellConnectionAvailable } from './parentBridge'
import { loadPicked, savePicked, withPickedState, type PickedCard } from './pickedCards'

export const useParentConnectionPick = (
  agentId: string | null,
  enabled: boolean,
  open: () => void,
) => {
  const latest = useRef(open)
  latest.current = open
  useEffect(() => {
    if (agentId) tellConnectionAvailable(agentId, enabled)
  }, [agentId, enabled])
  useEffect(() => {
    if (!enabled) return
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin || event.source !== window.parent) return
      const data: unknown = event.data
      if (typeof data !== 'object' || data === null) return
      if (Reflect.get(data, 'type') === CONNECTION_PICK_MESSAGE) latest.current()
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [enabled])
}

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
