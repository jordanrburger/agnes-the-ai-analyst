import type { ReactNode } from 'react'
import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { dateTime, StateView } from '../../patterns'
import { ResourceChip } from '../../patterns/ResourceChip'
import { ApiError } from '../../api/errors'
import { isRecipient, type AgentIndexRow } from '../agents-list/model'
import { SectionHead } from '../agents-list/agentParts'
import { conversationApi, type SessionFile } from './api'
import { pollEvery } from './refetchBackoff'
import { ConversationArtifactRow } from '../chat/ConversationArtifactRow'
import { ConversationFileRow } from '../chat/ConversationFileRow'
import { saveStamp } from '../chat/sessionFiles'
import type { ConversationList, PanelConversation, PanelFileAction } from './model'
import { chipLook, fileKind, momentOf, sourceText, type RunCardItem } from './runCardModel'

const HELPER_SCRIPTS = new Set([
  '.py',
  '.sh',
  '.bash',
  '.js',
  '.mjs',
  '.ts',
  '.rb',
  '.pl',
  '.ps1',
  '.bat',
])
const EMPTY = 'No files yet. Files you upload or the agent creates show up here.'
const EMPTY_WITH_ARTIFACTS =
  'Nothing here yet. Artifacts the agent opens or changes, and files you upload or it makes, show up here.'

function suffix(name: string): string {
  const dot = name.lastIndexOf('.')
  return dot >= 0 ? name.slice(dot).toLowerCase() : ''
}

const uploaded = (f: SessionFile) => f.path.startsWith('uploads/')

function conversationFiles(files: readonly SessionFile[]): SessionFile[] {
  const shown = files.filter(
    (f) => (uploaded(f) || f.path.startsWith('outputs/')) && !HELPER_SCRIPTS.has(suffix(f.name)),
  )
  const time = (f: SessionFile) => (f.modified_at ? Date.parse(f.modified_at) || 0 : 0)
  return shown
    .map((f, i) => ({ f, i }))
    .sort((x, y) => time(y.f) - time(x.f) || x.i - y.i)
    .map(({ f }) => f)
}

function runsWithFiles(items: readonly RunCardItem[]): RunCardItem[] {
  const time = (item: RunCardItem) => Date.parse(momentOf(item) ?? '') || 0
  return items.filter((item) => (item.files ?? []).length > 0).sort((x, y) => time(y) - time(x))
}

function downloadUrl(sessionId: string, path: string): string {
  return `/api/chat/sessions/${encodeURIComponent(sessionId)}/files/download?path=${encodeURIComponent(path)}`
}

function fileTitle(f: SessionFile): string {
  return [
    uploaded(f) ? 'You uploaded it' : 'The agent made it',
    f.modified_at ? dateTime(f.modified_at) : null,
  ]
    .filter(Boolean)
    .join(' · ')
}

export const UNAVAILABLE = 'Conversation files are not available on this instance right now.'

const retry = (onRetry: () => void) => (
  <Button type="button" variant="secondary" onClick={onRetry}>
    Retry
  </Button>
)

const NO_CONVERSATIONS: ConversationList = { live_session_id: null, items: [] }

export const listConversations = async (agent: AgentIndexRow): Promise<ConversationList> => {
  try {
    return await conversationApi.list(agent.id)
  } catch (e) {
    if (agent.is_default && e instanceof ApiError && e.status === 400) return NO_CONVERSATIONS
    throw e
  }
}

export function useConversationFiles(
  agent: AgentIndexRow,
  sessionId: string | null,
  refreshMs: number | false = false,
) {
  const recipient = isRecipient(agent)
  const live = useQuery({
    queryKey: ['agent-panel-live-session', agent.id],
    queryFn: () => listConversations(agent),
    enabled: !sessionId,
    refetchInterval: pollEvery(refreshMs),
    retry: false,
  })
  const session = sessionId ?? live.data?.live_session_id ?? null
  const files = useQuery({
    queryKey: ['agent-panel-files', session],
    queryFn: () => conversationApi.files(session!),
    enabled: Boolean(session),
    refetchInterval: pollEvery(refreshMs),
    retry: false,
  })
  const runs = useQuery({
    queryKey: ['agent-panel-run-files', agent.id, session],
    queryFn: async () => {
      try {
        return (await conversationApi.conversationRuns(agent.id, session!)).items
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return []
        throw e
      }
    },
    enabled: Boolean(session) && !recipient,
    refetchInterval: pollEvery(refreshMs),
    retry: false,
  })
  return { recipient, live, session, files, runs }
}

export const outputCount = (outputs: ReturnType<typeof useConversationFiles>): number =>
  (outputs.files.data ? conversationFiles(outputs.files.data.files).length : 0) +
  (outputs.runs.data ? runsWithFiles(outputs.runs.data).length : 0)

export function FilesTab({
  agent,
  sessionId,
  conversation,
}: {
  agent: AgentIndexRow
  sessionId: string | null
  conversation?: PanelConversation & { act: (request: PanelFileAction) => void }
}) {
  const artifacts = conversation?.artifacts ?? []
  const empty = conversation ? EMPTY_WITH_ARTIFACTS : EMPTY
  const artifactSection =
    artifacts.length > 0 ? (
      <section aria-label="Artifacts">
        <SectionHead label="Artifacts" />
        <div>
          {artifacts.map((item) => (
            <ConversationArtifactRow
              key={`${item.artifact_id}-${item.share_id ?? ''}`}
              item={item}
              onPick={() => {}}
              onShowBeside={
                conversation?.beside
                  ? () =>
                      conversation.act({
                        action: 'beside',
                        artifactId: item.artifact_id,
                        shareId: item.share_id ?? null,
                      })
                  : null
              }
            />
          ))}
        </div>
      </section>
    ) : null
  const withArtifacts = (rest: ReactNode) =>
    artifactSection ? (
      <div className="agent-panel-files">
        {artifactSection}
        {rest}
      </div>
    ) : (
      rest
    )
  const { recipient, live, session, files, runs } = useConversationFiles(agent, sessionId)

  if (!sessionId && live.isPending)
    return withArtifacts(<StateView state="loading" message="Loading files…" />)
  if (!sessionId && live.isError)
    return withArtifacts(
      <StateView
        state="failed"
        message="Files could not be loaded."
        action={retry(() => void live.refetch())}
      />,
    )
  if (!session)
    return artifactSection ? withArtifacts(null) : <StateView state="empty" message={empty} />
  if (files.isPending || (!recipient && runs.isPending))
    return withArtifacts(<StateView state="loading" message="Loading files…" />)

  const mine = files.data ? conversationFiles(files.data.files) : []
  const fromRuns = runs.data ? runsWithFiles(runs.data) : []
  if (
    files.isSuccess &&
    (recipient || runs.isSuccess) &&
    mine.length === 0 &&
    fromRuns.length === 0 &&
    artifacts.length === 0
  )
    return <StateView state="empty" message={empty} />

  const now = Date.now()
  return (
    <div className="agent-panel-files">
      {artifactSection}
      {files.isError && files.error instanceof ApiError && files.error.status === 503 ? (
        <StateView state="empty" message={UNAVAILABLE} />
      ) : files.isError ? (
        <StateView
          state="failed"
          message="Files from this conversation could not be loaded."
          action={retry(() => void files.refetch())}
        />
      ) : mine.length > 0 ? (
        <section aria-label="This conversation">
          <SectionHead label="This conversation" />
          {conversation ? (
            <div>
              {mine.map((f) => (
                <ConversationFileRow
                  key={f.path}
                  chatId={session}
                  file={f}
                  saved={
                    conversation.saves.find(
                      (entry) => entry.path === f.path && entry.stamp === saveStamp(f),
                    )?.state
                  }
                  onPreview={() => conversation.act({ action: 'preview', file: f })}
                  onSave={() => conversation.act({ action: 'save', file: f })}
                  onPublish={() => conversation.act({ action: 'publish', file: f })}
                />
              ))}
            </div>
          ) : (
            <ul className="run-card__files">
              {mine.map((f) => (
                <li key={f.path}>
                  <ResourceChip
                    {...chipLook(fileKind(f.name))}
                    name={f.name}
                    title={fileTitle(f)}
                    href={downloadUrl(session, f.path)}
                    size="md"
                    download
                  />
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}
      {runs.isError ? (
        <StateView
          state="failed"
          message="Files from runs could not be loaded."
          action={retry(() => void runs.refetch())}
        />
      ) : fromRuns.length > 0 ? (
        <section aria-label="From runs">
          <SectionHead label="From runs" />
          <div className="agent-panel-files__runs">
            {fromRuns.map((item) => (
              <div key={item.run_id}>
                <p className="agent-panel-files__when">{sourceText(item, now)}</p>
                <ul className="run-card__files" aria-label={`Files from ${sourceText(item, now)}`}>
                  {(item.files ?? []).map((file) => (
                    <li key={file.url}>
                      <ResourceChip
                        {...chipLook(file.kind)}
                        name={file.name}
                        href={file.url}
                        size="md"
                        download
                      />
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  )
}
