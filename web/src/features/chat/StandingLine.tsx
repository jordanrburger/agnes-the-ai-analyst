import { Button, ButtonInline, Textarea } from '@keboola/design'
import { RepeatIcon } from '@keboola/design/icons'
import { MarginNote, MarkBadge } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { useState } from 'react'
import { errorCode } from './api'
import type { NotesContext } from './notesContext'
import { standingFailure, type StandingEvent } from './standing'

const MAX_TEXT = 4000

export const StandingLine = ({
  event,
  context,
}: {
  event: StandingEvent
  context: NotesContext
}) => {
  const [current, setCurrent] = useState(event)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const { agentId } = context
  const fail = (failure: unknown, after?: () => void) => {
    const code = errorCode(failure)
    setBusy(false)
    setError(standingFailure(code))
    if (code === 'already_undone') setCurrent((e) => ({ ...e, undone: true }))
    if (
      code === 'undo_superseded' ||
      code === 'revision_superseded' ||
      code === 'instruction_not_found'
    )
      setCurrent((e) => ({ ...e, undoable: false }))
    after?.()
  }
  const undo = () => {
    if (!agentId) return
    setBusy(true)
    setError('')
    context.client.undoStanding(agentId, current.revisionId).then(
      () => {
        setBusy(false)
        setCurrent((e) => ({ ...e, undone: true }))
      },
      (failure: unknown) => fail(failure),
    )
  }
  const save = () => {
    const text = draft.trim()
    if (!text) {
      setError('Write the instruction first.')
      return
    }
    if (!agentId || text === current.text) {
      setEditing(false)
      return
    }
    setBusy(true)
    setError('')
    context.client
      .editStanding(agentId, current.instructionId, {
        text,
        expected_revision_id: current.revisionId,
        source_session_id: context.chatId,
        source_message_id: current.messageId,
      })
      .then(
        (row) => {
          setBusy(false)
          setEditing(false)
          setCurrent((e) => ({
            ...e,
            action: 'update',
            text: row.text,
            revisionId: row.revision_id,
            undone: false,
            undoable: true,
          }))
        },
        (failure: unknown) => fail(failure, () => setEditing(false)),
      )
  }
  const label = current.undone
    ? 'Standing instruction undone'
    : current.action === 'remove'
      ? 'Standing instruction removed'
      : current.action === 'update'
        ? 'Standing instruction updated'
        : 'New standing instruction'
  const actionable = !current.undone && current.undoable && agentId !== null
  const tools = actionable && (
    <>
      <ButtonInline color="link" onClick={undo} disabled={busy}>
        Undo
      </ButtonInline>
      {current.action !== 'remove' && (
        <ButtonInline
          color="link"
          disabled={busy}
          onClick={() => {
            setDraft(current.text)
            setError('')
            setEditing(true)
          }}
        >
          Edit
        </ButtonInline>
      )}
    </>
  )
  return (
    <MarginNote
      mark={
        <MarkBadge
          mark={<AgentAvatar seed={agentId ?? 'agent'} size={24} />}
          badge={<RepeatIcon />}
        />
      }
      label={label}
      settled={!editing}
      reveal={!editing}
      actions={!editing && tools ? tools : undefined}
    >
      {editing ? (
        <>
          <Textarea
            aria-label="Instruction text"
            maxLength={MAX_TEXT}
            value={draft}
            onValueChange={setDraft}
            disabled={busy}
          />
          <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <ButtonInline
              color="link"
              disabled={busy}
              onClick={() => {
                setEditing(false)
                setError('')
              }}
            >
              Cancel
            </ButtonInline>
            <Button size="small" onClick={save} disabled={busy}>
              Save
            </Button>
          </div>
        </>
      ) : (
        <span
          className={
            (current.action === 'remove') !== current.undone ? 'tw:line-through' : undefined
          }
        >
          {current.text}
        </span>
      )}
      {error && (
        <span role="status" className="tw:text-sm">
          {error}
        </span>
      )}
    </MarginNote>
  )
}
