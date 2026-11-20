import { Note } from '../../patterns'
import { humanError } from '../../api/errorMessages'
import { describeCommitError } from './uploads'
import type { AskContext } from '../../patterns/askContext'
import { BehindNote } from './BehindNote'
import { ChangesView } from './ChangesView'
import { CodeView } from './CodeView'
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
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-3">
      {session.publishNote ? <Note tone="neutral">{session.publishNote}</Note> : null}
      <BehindNote session={session} />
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
