import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { DeckRef } from '../../islands/deck-preview/events'
import type { ChatApi, SessionFile, SessionFiles } from './api'
import { decksFrom, deliveryOf, knownFrom, newestDeck, type Known } from './sessionFiles'

export interface SessionFilesState {
  data: SessionFiles | undefined
  isPending: boolean
  isError: boolean
  error: unknown
  count: number
  decks: DeckRef[]
  delivered: Readonly<Record<string, SessionFile[]>>
  refresh: () => void
}

export const useSessionFiles = ({
  client,
  chatId,
  lastAssistantId,
  onDeck,
}: {
  client: ChatApi
  chatId: string | null
  lastAssistantId: () => string | null
  onDeck: (file: SessionFile, decks: DeckRef[]) => void
}): SessionFilesState => {
  const queryClient = useQueryClient()
  const key = ['chat', 'files', chatId] as const
  const files = useQuery({
    queryKey: key,
    queryFn: () => client.files(chatId ?? ''),
    enabled: chatId !== null,
    retry: false,
    meta: { errorShownInline: true },
  })
  const baseline = useRef<{ chatId: string; known: Map<string, Known> } | null>(null)
  const [delivered, setDelivered] = useState<{
    chatId: string | null
    byMessage: Record<string, SessionFile[]>
  }>({ chatId, byMessage: {} })
  const latest = useRef({ chatId, lastAssistantId, onDeck, client })
  useEffect(() => {
    latest.current = { chatId, lastAssistantId, onDeck, client }
  })

  useEffect(() => {
    if (!chatId || !files.data) return
    if (baseline.current?.chatId === chatId) return
    baseline.current = { chatId, known: knownFrom(files.data.files) }
  }, [chatId, files.data])

  useEffect(() => {
    const onTurnEnd = async () => {
      const { chatId: id, client: api } = latest.current
      if (!id) return
      let listing: SessionFiles
      try {
        listing = await api.files(id)
      } catch {
        return
      }
      if (latest.current.chatId !== id) return
      queryClient.setQueryData(['chat', 'files', id], listing)
      const before = baseline.current?.chatId === id ? baseline.current.known : null
      baseline.current = { chatId: id, known: knownFrom(listing.files) }
      if (!before) return
      const delivery = deliveryOf(before, listing.files)
      const chips = [...delivery.fresh, ...delivery.rewritten]
      const messageId = latest.current.lastAssistantId()
      if (chips.length > 0 && messageId) {
        setDelivered((current) => {
          const same = current.chatId === id
          const existing = same ? (current.byMessage[messageId] ?? []) : []
          const merged = [
            ...existing,
            ...chips.filter((file) => !existing.some((e) => e.path === file.path)),
          ]
          return {
            chatId: id,
            byMessage: { ...(same ? current.byMessage : {}), [messageId]: merged },
          }
        })
      }
      const deck = newestDeck(delivery)
      if (deck) latest.current.onDeck(deck, decksFrom(listing.files))
    }
    const listen = () => void onTurnEnd()
    document.addEventListener('agnes:turn-end', listen)
    return () => document.removeEventListener('agnes:turn-end', listen)
  }, [queryClient])

  const refresh = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['chat', 'files', chatId] })
  }, [queryClient, chatId])

  return {
    data: files.data,
    isPending: chatId !== null && files.isPending,
    isError: files.isError,
    error: files.error,
    count: files.data?.files.length ?? 0,
    decks: files.data ? decksFrom(files.data.files) : [],
    delivered: delivered.chatId === chatId ? delivered.byMessage : {},
    refresh,
  }
}
