import { useEffect, useState } from 'react'
import { ConfirmAction } from '../../patterns'
import { NoteField } from './NoteField'

export interface RejectProgress {
  done: number
  total: number
}

export interface RejectDialogProps {
  open: boolean
  count?: number
  gap?: boolean
  skill?: boolean
  busy: boolean
  progress?: RejectProgress | null
  onCancel: () => void
  onConfirm: (note: string | null) => void
}

function copy(count: number, gap: boolean, skill: boolean) {
  if (skill && count === 1)
    return {
      title: 'Reject this skill proposal?',
      body: 'No skill is added or changed. The draft stays, marked rejected.',
      confirm: 'Reject',
      busy: 'Rejecting…',
    }
  if (gap)
    return {
      title: 'Dismiss this source gap?',
      body: 'Nothing reaches Review. The gap and its evidence stay, marked dismissed.',
      confirm: 'Dismiss',
      busy: 'Dismissing…',
    }
  if (count === 1)
    return {
      title: 'Reject this proposal?',
      body: 'Nothing changes in memory. The proposal and its evidence stay, marked rejected.',
      confirm: 'Reject',
      busy: 'Rejecting…',
    }
  return {
    title: `Reject ${count} proposals?`,
    body: `Nothing changes in memory. The ${count} proposals and their evidence stay, marked rejected.`,
    confirm: `Reject ${count}`,
    busy: 'Rejecting…',
  }
}

export function RejectDialog({
  open,
  count = 1,
  gap = false,
  skill = false,
  busy,
  progress = null,
  onCancel,
  onConfirm,
}: RejectDialogProps) {
  const [note, setNote] = useState('')
  useEffect(() => {
    if (open) setNote('')
  }, [open])
  const text = copy(count, gap, skill)
  return (
    <ConfirmAction
      open={open}
      title={text.title}
      body={text.body}
      confirmLabel={text.confirm}
      busyLabel={
        progress && progress.total > 1
          ? `Rejecting ${Math.min(progress.done + 1, progress.total)} of ${progress.total}…`
          : text.busy
      }
      busy={busy}
      tone="danger"
      onCancel={onCancel}
      onConfirm={() => onConfirm(note.trim() || null)}
    >
      <NoteField
        id="imp-reject-note"
        label={count > 1 ? 'Note for all (optional)' : 'Note (optional)'}
        value={note}
        onChange={setNote}
        disabled={busy}
      />
    </ConfirmAction>
  )
}
