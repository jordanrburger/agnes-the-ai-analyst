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
  const agent: ThreadAgent = {
    seed: row?.agent_id ?? brand,
    label: row?.agent_label ?? brand,
    isDefault: row?.agent_is_default ?? true,
  }
  const title = session.state.title ?? row?.title ?? 'Untitled chat'
  const history = useMemo(() => lastUserText(session.state), [session.state])
  const { status } = session
  const busy = chatId !== null && BUSY_PHASES.has(status.phase)
  const showStatus = status.message && status.phase !== 'readOnly'

  if (session.loadError) return <StateView state="not_found" message={session.loadError} />
  if (session.loading) return <StateView state="loading" message="Loading conversation…" />

  return (
    <div className="tw:flex tw:h-full tw:min-h-0 tw:flex-col">
      {chatId && (
        <div className="tw:px-4 tw:pt-4">
          <ThreadHeader title={title} agent={agent} />
        </div>
      )}
      <Transcript
        state={session.state}
        identity={{ seed: agent.seed, isDefault: agent.isDefault }}
        viewer={viewer}
        onRetry={session.resend}
        onDiscard={session.discard}
        onContinue={session.state.readOnly ? null : () => session.send('continue')}
      />
      {showStatus && (
        <div className="tw:mx-auto tw:w-full tw:max-w-3xl tw:px-4 tw:pb-2">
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
    </div>
  )
}
