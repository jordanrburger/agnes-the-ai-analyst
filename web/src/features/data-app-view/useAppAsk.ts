import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { withAskContext } from '../../patterns/askContext'
import { chatApi, type ChatApi } from '../chat/api'
import { EMPTY_TAKEN } from '../chat/attachments'
import { createJourneys } from '../chat/journeys'
import { useChatSession, type ChatSession } from '../chat/useChatSession'
import { appAskContext, askTabId, type AskTab } from './askModel'

export interface AppAsk {
  session: ChatSession
  client: ChatApi
  chatId: string | null
  value: string
  setValue: (value: string) => void
  started: boolean
  ask: (text: string) => void
  askFromCard: (text: string) => void
  openChat: (id: string | null, agentId?: string | null) => void
  agentId: string | null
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
  const [agentId, setAgentId] = useState<string | null>(null)
  const draft = useRef(value)
  const current = useRef<{ tab: AskTab | null; appName: string; question: string }>({
    tab,
    appName,
    question: '',
  })

  useEffect(() => {
    draft.current = value
    current.current = { ...current.current, tab, appName }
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
    createSession: async () => {
      const created = await client.createDataAppAsk(
        slug,
        askTabId(current.current.tab),
        current.current.question,
      )
      setAgentId(created.agent_id ?? null)
      return created
    },
  })

  const send = session.send
  const ask = useCallback(
    (text: string) => {
      const { tab: now, appName: name } = current.current
      current.current.question = text
      send(withAskContext(text, appAskContext(slug, name, now)))
    },
    [send, slug],
  )
  const sendFromCard = session.sendFromCard
  const askFromCard = useCallback(
    (text: string) => {
      const { tab: now, appName: name } = current.current
      sendFromCard(withAskContext(text, appAskContext(slug, name, now)))
    },
    [sendFromCard, slug],
  )

  return {
    session,
    client,
    chatId,
    value,
    setValue,
    started: session.state.items.length > 0,
    ask,
    askFromCard,
    agentId,
    openChat: (id: string | null, agent?: string | null) => {
      setAgentId(id === null ? null : (agent ?? null))
      setChatId(id)
    },
  }
}
