import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import type { LandingApi } from './landingApi'
import { LONG_RUN_MS, nudgeDismissed } from './notifyOffer'
import { browserNotifyOfferable, telegramBot } from './shellBridge'

export interface NotifyNudge {
  chatId: string | null
  stillRunning: boolean
  telegram: string | null
  browser: boolean
}

export const useNotifyNudge = ({
  chatId,
  turnInFlight,
  client,
}: {
  chatId: string | null
  turnInFlight: boolean
  client: LandingApi
}) => {
  const bot = telegramBot()
  const linked = useQuery({
    queryKey: ['telegram', 'status'],
    queryFn: () => client.telegramLinked(),
    enabled: bot !== '',
    retry: false,
    meta: { errorShownInline: true },
  })
  const [nudge, setNudge] = useState<NotifyNudge | null>(null)
  const offered = useRef(false)
  const live = useRef(turnInFlight)
  const chat = useRef(chatId)
  const pending = useRef<(() => void) | null>(null)
  const telegramLinked = linked.data === true

  useEffect(() => {
    live.current = turnInFlight
    chat.current = chatId
  })

  useEffect(() => {
    if (!turnInFlight || offered.current || nudgeDismissed() || pending.current) return
    const show = () => {
      if (offered.current) return
      const telegram = bot !== '' && !telegramLinked ? bot : null
      const browser = browserNotifyOfferable()
      if (!telegram && !browser) return
      offered.current = true
      setNudge({ chatId: chat.current, stillRunning: live.current, telegram, browser })
    }
    const timer = setTimeout(() => {
      if (!document.hidden) {
        show()
        return
      }
      const listener = () => {
        if (document.hidden) return
        document.removeEventListener('visibilitychange', listener)
        pending.current = null
        show()
      }
      pending.current = listener
      document.addEventListener('visibilitychange', listener)
    }, LONG_RUN_MS)
    return () => clearTimeout(timer)
  }, [turnInFlight, bot, telegramLinked])

  useEffect(
    () => () => {
      if (pending.current) document.removeEventListener('visibilitychange', pending.current)
    },
    [],
  )

  return nudge && nudge.chatId === chatId ? nudge : null
}
