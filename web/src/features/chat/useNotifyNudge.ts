import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import type { LandingApi } from './landingApi'
import { LONG_RUN_MS, nudgeDismissed } from './notifyOffer'
import { browserNotifyOfferable, telegramBot } from './shellBridge'

export interface NotifyNudge {
  stillRunning: boolean
  telegram: string | null
  browser: boolean
}

export const useNotifyNudge = ({
  chatId,
  turnInFlight,
  answerStarted = turnInFlight,
  client,
}: {
  chatId: string | null
  turnInFlight: boolean
  answerStarted?: boolean
  client: Pick<LandingApi, 'telegramLinked'>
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
  const [seen, setSeen] = useState({ chatId, turnInFlight })
  const [run, setRun] = useState({ chatId, started: turnInFlight && answerStarted })
  const started = turnInFlight && (answerStarted || (run.chatId === chatId && run.started))
  if (run.chatId !== chatId || run.started !== started) setRun({ chatId, started })
  if (seen.chatId !== chatId || seen.turnInFlight !== turnInFlight) {
    setSeen({ chatId, turnInFlight })
    if (nudge && (seen.chatId !== chatId || turnInFlight)) setNudge(null)
  }
  const offered = useRef(false)
  const live = useRef(turnInFlight)
  const pending = useRef<(() => void) | null>(null)
  const telegramLinked = linked.data === true

  useEffect(() => {
    live.current = turnInFlight
  })

  useEffect(() => {
    if (!started || offered.current || nudgeDismissed() || pending.current) return
    const show = () => {
      if (offered.current) return
      const telegram = bot !== '' && !telegramLinked ? bot : null
      const browser = browserNotifyOfferable()
      if (!telegram && !browser) return
      offered.current = true
      setNudge({ stillRunning: live.current, telegram, browser })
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
  }, [started, bot, telegramLinked])

  useEffect(
    () => () => {
      if (pending.current) document.removeEventListener('visibilitychange', pending.current)
    },
    [],
  )

  return nudge
}
