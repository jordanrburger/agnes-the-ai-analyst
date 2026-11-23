import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { withAskContext } from '../../patterns/askContext'
import { chatApi } from '../chat/api'
import { EMPTY_TAKEN } from '../chat/attachments'
import { createJourneys } from '../chat/journeys'
import { useChatSession, type ChatSession } from '../chat/useChatSession'
import { appAskContext, askTabId, type AskTab } from './askModel'

export interface AppAsk {
  session: ChatSession
  chatId: string | null
  value: string
  setValue: (value: string) => void
  started: boolean
  ask: (text: string) => void
  openChat: (id: string | null) => void
}

interface Options {
  api: ApiClient
  brand: string
  viewerEmail: string | undefined
  slug: string
  appName: string
  tab: AskTab | null
}

const noop = () => undefined

export function useAppAsk({ api, brand, viewerEmail, slug, appName, tab }: Options): AppAsk {
  const client = useMemo(() => chatApi(api), [api])
  const journeys = useMemo(() => createJourneys(async () => 200, false), [])
  const [chatId, setChatId] = useState<string | null>(null)
  const [value, setValue] = useState('')
  const draft = useRef(value)
  const current = useRef({ tab, appName })

  useEffect(() => {
    draft.current = value
    current.current = { tab, appName }
  })

  const session = useChatSession({
    api,
    chatId,
    brand,
    viewerEmail,
    newestFirst: false,
    embeddedAgent: null,
    journeys,
    onCreated: setChatId,
    onLeave: noop,
    onRestoreDraft: setValue,
    onResubmitted: noop,
    draftText: () => draft.current,
    composerAttachments: () => EMPTY_TAKEN,
    onRestoreAttachments: noop,
    memoryOff: () => false,
    pickedAgent: () => null,
    onAgentRefused: noop,
    onRestoreContext: noop,
    createSession: () => client.createDataAppAsk(slug, askTabId(current.current.tab)),
  })

  const send = session.send
  const ask = useCallback(
    (text: string) => {
      const { tab: now, appName: name } = current.current
      send(withAskContext(text, appAskContext(slug, name, now)))
    },
    [send, slug],
  )

  return { session, chatId, value, setValue, started: session.state.items.length > 0, ask, openChat: setChatId }
}
