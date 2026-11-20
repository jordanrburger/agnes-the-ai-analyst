import { Note } from '../../patterns'
import { humanError } from '../../api/errorMessages'
import { describeCommitError } from './uploads'
import type { AskContext } from '../../patterns/askContext'
import { BehindNote } from './BehindNote'
import { ChangesView } from './ChangesView'
import { CodeView } from './CodeView'
import { DraftSwitcher } from './DraftSwitcher'
import { ConflictPanel, type AskAgnes } from './ConflictPanel'
import type { CodeSession } from './useCodeSession'

export function CodeWorkspace({
  session,
  view,
  isDraft = false,
  onOpenFile = () => undefined,
  onAsk,
  askAgnes,
}: {
  session: CodeSession
  view: 'code' | 'changes'
  isDraft?: boolean
  onOpenFile?: (path: string) => void
  onAsk?: (context: AskContext) => void
  askAgnes?: AskAgnes
}) {
  if (session.pendingConflicts) return <ConflictPanel session={session} ask={askAgnes} />
  const { viewing } = session
  const backToMine = {
    label: 'Back to your draft',
    onClick: () => session.setViewing({ kind: 'mine' }),
  }
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-3">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <DraftSwitcher session={session} />
      </div>
      {viewing.kind === 'draft' ? (
        <Note tone="neutral" action={backToMine}>
          You are looking at {viewing.who}&apos;s draft. It is read-only; the preview and Publish
          stay on your draft.
        </Note>
      ) : viewing.kind !== 'mine' ? (
        <Note tone="neutral" action={backToMine}>
          You are looking at {viewing.kind === 'live' ? 'live' : 'main'}. It is read-only; the
          preview and Publish stay on your draft.
        </Note>
      ) : null}
      {session.foreignDraft ? (
        <Note tone="neutral">
          You are looking at {session.foreignDraft}&apos;s draft. It is read-only.
        </Note>
      ) : null}
      {session.startError ? (
        <Note tone="danger" actions={[{ label: 'Retry', onClick: session.retryStart }]}>
          Your draft was created but couldn&apos;t start: {session.startError}
        </Note>
      ) : null}
      {session.notice ? <Note tone="neutral">{session.notice}</Note> : null}
      {session.publishNote ? <Note tone="neutral">{session.publishNote}</Note> : null}
      {viewing.kind === 'mine' ? <BehindNote session={session} /> : null}
      {session.updateError ? (
        <Note tone="danger" heading="Couldn't update the draft">
          {describeCommitError(session.updateError, humanError)}
        </Note>
      ) : null}
      {view === 'code' ? (
        <CodeView session={session} onAsk={onAsk} />
      ) : (
        <ChangesView session={session} isDraft={isDraft} onOpenFile={onOpenFile} />
      )}
    </div>
  )
}
