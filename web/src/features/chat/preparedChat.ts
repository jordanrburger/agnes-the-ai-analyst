import { useCallback, useEffect, useRef } from 'react'
import type { ApiClient } from '../../api/client'
import { chatApi } from './api'
import { landingApi } from './landingApi'

export const PREPARED_CHAT_TTL_MS = 50_000

export interface ChatPreparation {
  create: () => Promise<string>
  release: (chatId: string) => Promise<unknown>
}

export const chatPreparation = (api: ApiClient): ChatPreparation => {
  const chat = chatApi(api)
  const lifecycle = landingApi(api)
  return {
    create: async () => {
      const row = await chat.create()
      void chat.prepare(row.id).catch(() => {})
      return row.id
    },
    release: (chatId) => lifecycle.release(chatId),
  }
}

interface Held {
  promise: Promise<string | null>
  timer: ReturnType<typeof setTimeout> | null
}

export const usePreparedChat = (preparation: ChatPreparation | null) => {
  const held = useRef<Held | null>(null)

  const drop = useCallback(() => {
    const current = held.current
    held.current = null
    if (!current) return
    if (current.timer !== null) clearTimeout(current.timer)
    void current.promise
      .then((id) => (id && preparation ? preparation.release(id) : null))
      .catch(() => {})
  }, [preparation])

  useEffect(() => drop, [drop])

  const warm = useCallback(() => {
    if (!preparation || held.current) return
    const entry: Held = { promise: preparation.create().catch(() => null), timer: null }
    entry.timer = setTimeout(() => {
      if (held.current === entry) drop()
    }, PREPARED_CHAT_TTL_MS)
    held.current = entry
  }, [preparation, drop])

  const claim = useCallback((): Promise<string | null> => {
    const current = held.current
    held.current = null
    if (!current) return Promise.resolve(null)
    if (current.timer !== null) clearTimeout(current.timer)
    return current.promise
  }, [])

  return { warm, claim, release: drop }
}
