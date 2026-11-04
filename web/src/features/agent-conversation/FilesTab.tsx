import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { dateTime, StateView } from '../../patterns'
import { ResourceChip } from '../../patterns/ResourceChip'
import { ApiError } from '../../api/errors'
import { isRecipient, type AgentIndexRow } from '../agents-list/model'
import { SectionHead } from '../agents-list/agentParts'
import { conversationApi, type SessionFile } from './api'
import { ConversationArtifactRow } from '../chat/ConversationArtifactRow'
import type { ConversationArtifact } from '../chat/model'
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
const EMPTY =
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

export function FilesTab({
  agent,
  sessionId,
  artifacts = [],
}: {
  agent: AgentIndexRow
  sessionId: string | null
  artifacts?: readonly ConversationArtifact[]
}) {
  const recipient = isRecipient(agent)
  const live = useQuery({
    queryKey: ['agent-panel-live-session', agent.id],
    queryFn: () => conversationApi.list(agent.id),
    enabled: !sessionId,
    retry: false,
  })
  const session = sessionId ?? live.data?.live_session_id ?? null
  const files = useQuery({
    queryKey: ['agent-panel-files', session],
    queryFn: () => conversationApi.files(session!),
    enabled: Boolean(session),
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
    retry: false,
  })

  if (!sessionId && live.isPending) return <StateView state="loading" message="Loading files…" />
  if (!sessionId && live.isError)
    return (
      <StateView
        state="failed"
        message="Files could not be loaded."
        action={retry(() => void live.refetch())}
      />
    )
  if (!session) return <StateView state="empty" message={EMPTY} />
  if (files.isPending || (!recipient && runs.isPending))
    return <StateView state="loading" message="Loading files…" />

  const mine = files.data ? conversationFiles(files.data.files) : []
  const fromRuns = runs.data ? runsWithFiles(runs.data) : []
  if (
    files.isSuccess &&
    (recipient || runs.isSuccess) &&
    mine.length === 0 &&
    fromRuns.length === 0 &&
    artifacts.length === 0
  )
    return <StateView state="empty" message={EMPTY} />

  const now = Date.now()
  return (
    <div className="agent-panel-files">
      {artifacts.length > 0 && (
        <section aria-label="Artifacts">
          <SectionHead label="Artifacts" />
          <div>
            {artifacts.map((item) => (
              <ConversationArtifactRow
                key={`${item.artifact_id}-${item.share_id ?? ''}`}
                item={item}
                onPick={() => {}}
                onShowBeside={null}
              />
            ))}
          </div>
        </section>
      )}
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
