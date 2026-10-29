import { Button, ButtonInline, ChatNotice, Textarea } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { AppLink } from '../../patterns/AppLink'
import { PromoteNoteDialog, type PromotionDraftResult } from '../user-memory/PromoteNoteDialog'
import { errorStatus, type ChatApi, type MemoryRow } from './api'
import {
  cancelDelete,
  COLLAPSED,
  deletedNotes,
  flagLines,
  initialState,
  maySuggest,
  noteHeading,
  outcomeCopy,
  scheduleDelete,
  stateFromRow,
  type NoteState,
  type UserNote,
} from './userNotes'

const MAX_NOTE = 2000

const flagKindsOfRow = (row: MemoryRow) =>
  row.flags.map((f) => (typeof f.kind === 'string' ? f.kind : 'directive'))
const SAVE_FAILED = "Couldn't save this note. Try again."

export const UserNoteLine = ({ note, client }: { note: UserNote; client: ChatApi }) => {
  const queryClient = useQueryClient()
  const [current, setCurrent] = useState(note)
  const [state, setState] = useState<NoteState>(() => initialState(note))
  const [noUndo, setNoUndo] = useState(false)
  const [editingActive, setEditingActive] = useState(false)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [deleteSent, setDeleteSent] = useState(false)
  const [hidden, setHidden] = useState(false)
  const [promoting, setPromoting] = useState<{
    text: string
    draft: PromotionDraftResult
  } | null>(null)
  const needsIndex = note.reloaded || note.replaces !== null
  const index = useQuery({
    queryKey: ['chat', 'memories', note.agentId],
    queryFn: () => client.memories(note.agentId),
    enabled: needsIndex,
    retry: false,
    meta: { errorShownInline: true },
  })
  const [reconciled, setReconciled] = useState(!note.reloaded)
  if (!reconciled && (index.isSuccess || index.isError)) {
    setReconciled(true)
    if (index.isError) {
      const status = errorStatus(index.error)
      if (status === 403 || status === 404) setHidden(true)
      else setState('unchecked')
    } else {
      const row = index.data.find((r) => r.id === note.id)
      const next = stateFromRow(note, row, deletedNotes.has(note.id))
      setState(next.state)
      setNoUndo(next.noUndo)
      setDeleteSent(next.state === 'dismissed')
      if (row)
        setCurrent((n) => ({
          ...n,
          content: row.content,
          reason: row.reason ?? n.reason,
          flagKinds: flagKindsOfRow(row),
        }))
    }
  }
  if (hidden) return null
  const oldText = current.replaces
    ? index.data?.find((r) => r.id === current.replaces)?.content
    : undefined

  const write = (
    action: string,
    content: string | undefined,
    done: (row: MemoryRow) => void,
    failure: string,
    goneOnMissing: boolean,
    failureByStatus: Readonly<Record<number, string>> = {},
  ) => {
    setBusy(true)
    setError('')
    client.memoryAction(current.agentId, current.id, action, content).then(
      (row) => {
        setBusy(false)
        void queryClient.invalidateQueries({ queryKey: ['chat', 'memories', current.agentId] })
        done(row)
      },
      (failed: unknown) => {
        setBusy(false)
        const status = errorStatus(failed)
        if (status === 403) setState('locked')
        else if (goneOnMissing && (status === 404 || status === 409)) setState('gone')
        else setError(failureByStatus[status] ?? failure)
      },
    )
  }

  const contentFromDraft = () => {
    if (state !== 'editing') return undefined
    const text = draft.trim()
    if (!text) {
      setError("A note can't be empty.")
      return null
    }
    return text
  }

  const save = () => {
    const content = contentFromDraft()
    if (content === null) return
    write(
      'approve',
      content,
      (row) => {
        if (row.status !== 'active') {
          setState('gone')
          return
        }
        setCurrent((n) => ({ ...n, content: row.content, flagKinds: flagKindsOfRow(row) }))
        setState('saved')
      },
      SAVE_FAILED,
      true,
    )
  }

  const sendSuggestion = (content: string | undefined) =>
    write(
      'suggest',
      content,
      (row) => {
        setPromoting(null)
        setState(row.status === 'suggested' ? 'suggested' : 'gone')
      },
      "Couldn't suggest this note. Try again.",
      true,
      {
        400: "Suggesting for everyone isn't available here.",
        501: "Suggesting for everyone isn't available here.",
      },
    )

  const suggest = () => {
    const content = contentFromDraft()
    if (content === null) return
    setBusy(true)
    setError('')
    const edited = content !== undefined && content !== current.content ? content : undefined
    client.promotionDraft(current.agentId, current.id, edited).then(
      (draft) => {
        setBusy(false)
        setPromoting({ text: content ?? current.content, draft })
      },
      (failed: unknown) => {
        setBusy(false)
        const status = errorStatus(failed)
        if (status === 404 || status === 501) sendSuggestion(content)
        else if (status === 403) setState('locked')
        else if (status === 409) setState('gone')
        else if (status === 422)
          setError('This note stays with you; it cannot be suggested for everyone.')
        else setError("Couldn't suggest this note. Try again.")
      },
    )
  }

  const saveEdit = () => {
    const text = draft.trim()
    if (!text) {
      setError("A note can't be empty.")
      return
    }
    write(
      'edit',
      text,
      (row) => {
        if (row.status !== 'active') {
          setState('gone')
          return
        }
        setCurrent((n) => ({ ...n, content: row.content, flagKinds: flagKindsOfRow(row) }))
        setEditingActive(false)
        setState('remembered')
      },
      SAVE_FAILED,
      false,
    )
  }

  const dismiss = () => {
    setError('')
    setState('dismissed')
    scheduleDelete(current.id, (keepalive) => {
      setDeleteSent(true)
      client.deleteMemory(current.agentId, current.id, keepalive).catch((failed: unknown) => {
        deletedNotes.delete(current.id)
        setDeleteSent(false)
        if (errorStatus(failed) === 403) setState('locked')
        else {
          setState('proposal')
          setError("Couldn't dismiss this note. Try again.")
        }
      })
    })
  }

  const edit = (active: boolean) => {
    setDraft(current.content)
    setEditingActive(active)
    setError('')
    setState('editing')
  }

  const cancel = () => {
    setError('')
    setState(editingActive ? 'remembered' : 'proposal')
    setEditingActive(false)
  }

  const primary = (label: string, run: () => void) => (
    <Button key={label} size="small" onClick={run} disabled={busy}>
      {label}
    </Button>
  )
  const link = (label: string, run: () => void) => (
    <ButtonInline key={label} color="link" onClick={run} disabled={busy}>
      {label}
    </ButtonInline>
  )

  const choices = (): ReactNode[] => {
    if (maySuggest(current))
      return current.scope === 'organization'
        ? [primary('Suggest for everyone', suggest), link('Save for me', save)]
        : [primary('Save for me', save), link('Suggest for everyone', suggest)]
    return [primary(current.replaces ? 'Replace' : 'Save', save)]
  }

  const controls = (): ReactNode[] => {
    if (state === 'editing')
      return editingActive
        ? [primary('Save', saveEdit), link('Cancel', cancel)]
        : [...choices(), link('Cancel', cancel)]
    if (state === 'proposal')
      return [...choices(), link('Edit', () => edit(false)), link('Dismiss', dismiss)]
    if (state === 'saved' && !noUndo)
      return [
        link('Undo', () =>
          write(
            'revert',
            undefined,
            () => setState('proposal'),
            "Couldn't undo. Try again.",
            false,
          ),
        ),
      ]
    if (state === 'dismissed' && !deleteSent)
      return [
        link('Undo', () => {
          cancelDelete(current.id)
          setState('proposal')
        }),
      ]
    if (state === 'remembered')
      return [
        link('Undo', () =>
          write('undo', undefined, () => setState('undone'), "Couldn't undo. Try again.", false),
        ),
        link('Edit', () => edit(true)),
      ]
    return []
  }

  const suffix = state === 'saved' || state === 'remembered' ? '' : ' Check it before saving.'
  const flags = flagLines(current.flagKinds, suffix)
  const buttons = controls()
  return (
    <ChatNotice tone="info">
      <div className="tw:flex tw:flex-col tw:gap-2">
        {COLLAPSED.has(state) ? (
          <span role="status">{outcomeCopy(state, current, noUndo)}</span>
        ) : state === 'remembered' ? (
          <span>
            <strong>Remembered: </strong>
            {current.content}
          </span>
        ) : (
          <>
            <strong>{noteHeading(current, editingActive)}</strong>
            {oldText && !editingActive && <span className="tw:line-through">{oldText}</span>}
            {state === 'editing' ? (
              <Textarea
                aria-label="Note text"
                maxLength={MAX_NOTE}
                value={draft}
                onValueChange={setDraft}
                disabled={busy}
              />
            ) : (
              <span>{current.content}</span>
            )}
          </>
        )}
        {(state === 'remembered' || state === 'proposal' || state === 'editing') &&
          current.origin === 'observed' &&
          current.reason && <span className="tw:text-muted-foreground">{current.reason}</span>}
        {(state === 'saved' ||
          state === 'remembered' ||
          state === 'proposal' ||
          state === 'editing') &&
          flags.map((line) => <span key={line}>{line}</span>)}
        {state === 'saved' && <AppLink href="/settings/memory">See all notes</AppLink>}
        {buttons.length > 0 && (
          <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">{buttons}</div>
        )}
        {error && <span role="status">{error}</span>}
      </div>
      {promoting && !COLLAPSED.has(state) && (
        <PromoteNoteDialog
          noteId={current.id}
          noteText={promoting.text}
          leavesNotes
          loadDraft={() => Promise.resolve(promoting.draft)}
          busy={busy}
          error={error || undefined}
          onCancel={() => {
            setError('')
            setPromoting(null)
          }}
          onSubmit={sendSuggestion}
        />
      )}
    </ChatNotice>
  )
}
