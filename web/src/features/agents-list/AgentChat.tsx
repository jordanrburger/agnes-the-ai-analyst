import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { ConfirmAction } from '../../patterns'
import {
  AgentConversationHostContext,
  type AgentConversationHost,
} from '../agent-conversation/host'
import { ChatPage } from '../chat/ChatPage'
import { chatSettings } from '../chat/chatSettings'
import type { DiscussSearch } from '../chat/discussLink'
import { StreamSealingContext } from '../chat/streamSealing'
import { DISCARD_EDITS } from './unsavedEdits'

export function AgentChat({
  api,
  bootstrap,
  agentRef,
  startSession,
  question,
  host,
}: {
  api: ApiClient
  bootstrap: Bootstrap
  agentRef: string
  startSession: string | null
  question?: string
  host: AgentConversationHost
}) {
  const [chatId, setChatId] = useState(startSession)
  const [link, setLink] = useState<DiscussSearch>(() => (question ? { q: question } : {}))
  const [unsaved, setUnsaved] = useState(false)
  const [switching, setSwitching] = useState<{ to: string | null; pinned?: boolean } | null>(null)
  const dropQuestion = () => setLink(({ q: _q, ...rest }) => rest)
  const reportUnsaved = host.onUnsavedChange
  const shared = useMemo<AgentConversationHost>(
    () => ({
      ...host,
      onUnsavedChange: (next) => {
        setUnsaved(next)
        reportUnsaved(next)
      },
    }),
    [host, reportUnsaved],
  )
  const apply = (to: string | null, pinned?: boolean) => {
    if (to !== null && pinned !== undefined) host.onSession(to, pinned, true)
    setChatId(to)
  }
  const switchTo = (to: string | null, pinned?: boolean) => {
    if (to === chatId) return
    if (unsaved) setSwitching({ to, pinned })
    else apply(to, pinned)
  }
  return (
    <StreamSealingContext.Provider value={bootstrap.chat_stream_block_sealing !== false}>
      <AgentConversationHostContext.Provider value={shared}>
        <ChatPage
          api={api}
          {...chatSettings(bootstrap)}
          chatId={chatId}
          landingPreview={null}
          embeddedAgent={agentRef}
          link={link}
          onCreated={setChatId}
          onOpen={switchTo}
          onClearLink={() => setLink({})}
          onClearQuestion={dropQuestion}
          onClearAgent={dropQuestion}
          onNewChat={() => switchTo(null)}
        />
        <ConfirmAction
          open={switching !== null}
          title={DISCARD_EDITS.title}
          body={DISCARD_EDITS.body}
          confirmLabel={DISCARD_EDITS.confirmLabel}
          busy={false}
          onCancel={() => setSwitching(null)}
          onConfirm={() => {
            if (switching) apply(switching.to, switching.pinned)
            setSwitching(null)
          }}
        />
      </AgentConversationHostContext.Provider>
    </StreamSealingContext.Provider>
  )
}
