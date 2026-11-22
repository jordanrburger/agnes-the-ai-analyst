import { Note, Timestamp, pluralize } from '../../patterns'
import type { CodeSession } from './useCodeSession'

export function BehindNote({ session }: { session: CodeSession }) {
  const { behind } = session
  if (!behind) return null
  const who = behind.deployed_by || 'Someone'
  const reason = session.dirty
    ? 'Save or discard your unsaved edits first'
    : session.locked
      ? 'Wait until Agnes finishes'
      : null
  const canUpdate = session.canEdit && !session.updating && reason === null
  return (
    <Note
      tone="warn"
      heading="Draft is behind live"
      actions={
        canUpdate ? [{ label: 'Update draft from live', onClick: () => void session.update() }] : []
      }
    >
      Live changed after this draft started. {who} published {pluralize(behind.count, 'commit')} (
      {behind.deployed_at ? <Timestamp value={behind.deployed_at} mode="relative" /> : 'earlier'}
      ).
      {session.canEdit && reason ? ` ${reason}.` : null}
      {session.updating ? ' Updating the draft…' : null}
    </Note>
  )
}
