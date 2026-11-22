import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import {
  AgentConversationHostContext,
  type AgentConversationHost,
} from '../agent-conversation/host'
import { ChatPage } from '../chat/ChatPage'
import { chatSettings } from '../chat/chatSettings'
import type { DiscussSearch } from '../chat/discussLink'
import { StreamSealingContext } from '../chat/streamSealing'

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
  const dropQuestion = () => setLink(({ q: _q, ...rest }) => rest)
  return (
    <StreamSealingContext.Provider value={bootstrap.chat_stream_block_sealing !== false}>
      <AgentConversationHostContext.Provider value={host}>
        <ChatPage
          api={api}
          {...chatSettings(bootstrap)}
          chatId={chatId}
          landingPreview={null}
          embeddedAgent={agentRef}
          link={link}
          onCreated={setChatId}
          onOpen={setChatId}
          onClearLink={() => setLink({})}
          onClearQuestion={dropQuestion}
          onClearAgent={dropQuestion}
          onNewChat={() => setChatId(null)}
        />
      </AgentConversationHostContext.Provider>
    </StreamSealingContext.Provider>
  )
}
