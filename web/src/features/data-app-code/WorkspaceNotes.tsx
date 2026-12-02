import { Note } from '../../patterns'
import { humanError } from '../../api/errorMessages'
import { BehindNote } from './BehindNote'
import { describeCommitError } from './uploads'
import type { CodeSession } from './useCodeSession'

export function hasWorkspaceNotes(session: CodeSession): boolean {
  return (
    session.viewing.kind !== 'mine' ||
    Boolean(session.foreignDraft) ||
    Boolean(session.startError) ||
    Boolean(session.notice) ||
    Boolean(session.publishNote) ||
    Boolean(session.behind) ||
    Boolean(session.updateError)
  )
}

export function WorkspaceNotes({ session }: { session: CodeSession }) {
  const { viewing } = session
  const backToMine = {
    label: 'Back to your draft',
    onClick: () => session.setViewing({ kind: 'mine' }),
  }
  return (
    <>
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
    </>
  )
}

export function hasFileNotes(session: CodeSession): boolean {
  return Boolean(session.conflict) || Boolean(session.saveError)
}

export function FileNotes({ session }: { session: CodeSession }) {
  const [firstConflict] = session.conflict?.paths ?? []
  return (
    <>
      {session.conflict ? (
        <Note tone="warn" action={{ label: 'Reload', onClick: session.reloadFromServer }}>
          Someone changed {firstConflict ?? 'a file'}
          {session.conflict.paths.length > 1
            ? ` and ${session.conflict.paths.length - 1} more`
            : ''}{' '}
          after you opened it
        </Note>
      ) : null}
      {session.saveError ? (
        <Note tone="danger" heading="Couldn't save">
          {describeCommitError(session.saveError, humanError)}
        </Note>
      ) : null}
    </>
  )
}
