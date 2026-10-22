import { ChatNotice } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { StateView } from '../../patterns'
import { chatApi } from './api'
import { Composer } from './Composer'
import type { StreamStatus } from './stream'
import { ThreadHeader, type ThreadAgent } from './ThreadHeader'
import { lastUserText } from './transcriptReducer'
import { Transcript } from './Transcript'
import { useChatSession } from './useChatSession'
import { useComposerDraft } from './useComposerDraft'
import { useViewportRest } from './useViewportRest'

export interface ChatPageProps {
  api: ApiClient
  chatId: string | null
  brand: string
  viewer: { name: string | undefined; email: string | undefined }
  onCreated: (chatId: string) => void
}

const BUSY_PHASES: ReadonlySet<StreamStatus['phase']> = new Set([
  'connecting',
  'reconnecting',
  'quiescing',
])

const statusTone = (status: StreamStatus) =>
  status.phase === 'failed' ? 'error' : status.phase === 'readOnly' ? 'warn' : 'info'

export const ChatPage = ({ api, chatId, brand, viewer, onCreated }: ChatPageProps) => {
  const draft = useComposerDraft(viewer.email ?? '', chatId)
  const viewport = useViewportRest()
  const session = useChatSession({
    api,
    chatId,
    brand,
    onCreated,
    onRestoreDraft: draft.restore,
  })
  const sessions = useQuery({
    queryKey: ['chat', 'sessions'],
    queryFn: () => chatApi(api).sessions(),
  })
  const row = sessions.data?.find((s) => s.id === chatId)
  const isDefault = row?.agent_is_default ?? true
  const agent: ThreadAgent = {
    seed: row?.agent_id ?? brand,
    label: isDefault ? brand : (row?.agent_name ?? row?.agent_label ?? brand),
    isDefault,
  }
  const title = session.state.title ?? row?.title ?? 'Untitled chat'
  const history = useMemo(() => lastUserText(session.state), [session.state])
  const { status } = session
  const busy = chatId !== null && BUSY_PHASES.has(status.phase)
  const showStatus = status.message && status.phase !== 'readOnly'

  return (
    <div
      ref={viewport.ref}
      style={{ height: viewport.height }}
      className="tw:flex tw:min-h-0 tw:flex-col tw:overflow-hidden"
    >
      {session.loadError ? (
        <StateView state="not_found" message={session.loadError} />
      ) : session.loading ? (
        <StateView state="loading" message="Loading conversation…" />
      ) : (
        <>
          {chatId && (
            <div className="tw:px-4 tw:pt-4">
              <ThreadHeader title={title} agent={agent} />
            </div>
          )}
          <Transcript
            state={session.state}
            identity={{ seed: agent.seed, isDefault: agent.isDefault }}
            viewer={viewer}
            onRetry={(clientMsgId) => {
              const text = session.resend(clientMsgId)
              if (text && draft.value.trim() === text.trim()) draft.setValue('')
            }}
            onDiscard={session.discard}
            onContinue={session.state.readOnly ? null : () => session.send('continue')}
          />
          {showStatus && (
            <div className="tw:mx-auto tw:w-full tw:max-w-4xl tw:px-4 tw:pb-2">
              <ChatNotice tone={statusTone(status)}>{status.message}</ChatNotice>
            </div>
          )}
          <Composer
            value={draft.value}
            onValueChange={draft.setValue}
            onSend={session.send}
            onStop={session.stop}
            streaming={session.state.turnInFlight}
            busy={busy}
            readOnly={session.state.readOnly}
            history={history}
          />
        </>
      )}
    </div>
  )
}
