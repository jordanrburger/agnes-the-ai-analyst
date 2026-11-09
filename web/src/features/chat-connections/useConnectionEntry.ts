import { useEffect, useRef } from 'react'
import { CONNECTION_PICK_MESSAGE } from '../agent-conversation/model'
import type { TranscriptItem } from '../chat/model'
import type { ChatConnectionsClient, ConnectionCard } from './api'
import { connectionCardOf } from './connectionCardResult'
import { returnedSource } from './returnParams'

export const CONNECTION_OFFER_TOOL = 'mcp__agnes__connection_offer'

export const connectionOfferResult = (card: ConnectionCard) => ({ connection_card: card })

const shows = (items: readonly TranscriptItem[], sourceId: string) =>
  items.some(
    (item) =>
      item.kind === 'message' &&
      item.message.parts.some(
        (part) => part.type === 'tool' && connectionCardOf(part)?.source_id === sourceId,
      ),
  )

export const useParentConnectionPick = (enabled: boolean, open: () => void) => {
  const latest = useRef(open)
  latest.current = open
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

export const useReturnedConnection = ({
  enabled,
  chatId,
  loaded,
  items,
  client,
  show,
}: {
  enabled: boolean
  chatId: string | null
  loaded: boolean
  items: readonly TranscriptItem[]
  client: ChatConnectionsClient
  show: (card: ConnectionCard) => void
}) => {
  const handled = useRef<string | null>(null)
  const latestShow = useRef(show)
  latestShow.current = show
  useEffect(() => {
    if (!enabled || !chatId || !loaded) return
    const sourceId = returnedSource(chatId)
    const key = `${chatId}:${sourceId ?? ''}`
    if (!sourceId || handled.current === key) return
    handled.current = key
    if (shows(items, sourceId)) return
    client.card({ sourceId }, chatId).then(
      (card) => latestShow.current(card),
      () => undefined,
    )
  }, [enabled, chatId, loaded, items, client])
}
