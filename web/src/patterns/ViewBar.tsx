import { Button, FormGroup, TextInput } from '@keboola/design'
import { Layers } from '@keboola/design/icons'
import { useEffect, useState, type ReactNode } from 'react'
import { AppliedFilters } from './AppliedFilters'
import { ConfirmAction } from './ConfirmAction'
import { LeaveGuard } from './leaveGuard'
import { useLookNext } from './look'
import { MAX_VIEW_DESCRIPTION, MAX_VIEW_NAME, type ViewDraft } from './savedViews'

export type ViewBarEditing =
  | { mode: 'create' }
  | { mode: 'edit'; view: { id: string; name: string; description?: string } }

export interface ViewBarActions {
  open: boolean
  onSaveAs: () => void
  onSave?: () => void
  onReset?: () => void
}

export interface ViewBarProps {
  editing: ViewBarEditing | null
  takenNames: readonly string[]
  chips: ReactNode
  hasChips: boolean
  note: string | null
  emptyHint: string
  actions?: ViewBarActions | null
  filter: ReactNode
  tools: ReactNode
  narrow: boolean
  onCancel: () => void
  onSubmit: (draft: ViewDraft) => void
  onDelete?: () => void
  onDirtyChange?: (dirty: boolean) => void
}

function ViewBarButtons({ actions }: { actions: ViewBarActions }) {
  const { onSaveAs, onSave, onReset } = actions
  return (
    <span className="index-viewbar__actions">
      {onSave ? (
        <>
          {onReset && (
            <Button type="button" variant="invisible" size="small" onClick={onReset}>
              Reset
            </Button>
          )}
          <Button type="button" variant="invisible" size="small" onClick={onSaveAs}>
            Save as new view
          </Button>
          <Button type="button" variant="secondary" size="small" onClick={onSave}>
            Save view
          </Button>
        </>
      ) : (
        <Button type="button" variant="secondary" size="small" onClick={onSaveAs}>
          Save as view
        </Button>
      )}
    </span>
  )
}

export function ViewBar({
  editing,
  takenNames,
  chips,
  hasChips,
  note,
  emptyHint,
  actions,
  filter,
  tools,
  narrow,
  onCancel,
  onSubmit,
  onDelete,
  onDirtyChange,
}: ViewBarProps) {
  const lookNext = useLookNext()
  const showActions = Boolean(actions?.open)
  if (!editing && !hasChips && !showActions) return null
  if (!editing && !lookNext) {
    return (
      <div className="index-viewbar">
        <div
          className={
            narrow
              ? 'fbar-viewbar index-viewbar__row index-viewbar__row--narrow'
              : 'fbar-viewbar index-viewbar__row'
          }
        >
          <div className="index-viewbar__main">
            {hasChips ? chips : <span className="index-viewbar__hint">{note ?? emptyHint}</span>}
          </div>
          {actions && showActions && <ViewBarButtons actions={actions} />}
        </div>
      </div>
    )
  }
  if (!editing) {
    return (
      <AppliedFilters
        chips={chips}
        hasChips={hasChips}
        note={note ?? emptyHint}
        end={actions && showActions ? <ViewBarButtons actions={actions} /> : null}
      />
    )
  }
  return (
    <section
      aria-label={editing.mode === 'create' ? 'New view' : 'Edit view'}
      className="index-viewbar index-viewbar--editing"
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || !event.currentTarget.contains(event.target as Node)) return
        if ((event.target as HTMLElement).closest('[role="dialog"], [role="menu"]')) return
        event.stopPropagation()
        onCancel()
      }}
    >
      <ViewForm
        key={editing.mode === 'edit' ? editing.view.id : 'new'}
        editing={editing}
        takenNames={takenNames}
        narrow={narrow}
        note={note}
        onCancel={onCancel}
        onSubmit={onSubmit}
        onDelete={onDelete}
        onDirtyChange={onDirtyChange}
      />
      <div className="index-viewbar__chiprow">
        <div className="fbar-viewbar index-viewbar__chipbar">
          <div className="index-viewbar__chips">
            {hasChips && chips}
            {filter}
          </div>
          <div className="index-viewbar__tools">{tools}</div>
        </div>
      </div>
    </section>
  )
}

function ViewForm({
  editing,
  takenNames,
  narrow,
  note,
  onCancel,
  onSubmit,
  onDelete,
  onDirtyChange,
}: {
  editing: ViewBarEditing
  takenNames: readonly string[]
  narrow: boolean
  note: string | null
  onCancel: () => void
  onSubmit: (draft: ViewDraft) => void
  onDelete?: () => void
  onDirtyChange?: (dirty: boolean) => void
}) {
  const initial = editing.mode === 'edit' ? editing.view : { name: '', description: undefined }
  const [name, setName] = useState(initial.name)
  const [description, setDescription] = useState(initial.description ?? '')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [confirmDiscard, setConfirmDiscard] = useState(false)
  const trimmed = name.trim()
  const dirty =
    trimmed !== initial.name.trim() || description.trim() !== (initial.description ?? '').trim()
  useEffect(() => {
    onDirtyChange?.(dirty)
  }, [dirty, onDirtyChange])
  useEffect(() => () => onDirtyChange?.(false), [onDirtyChange])
  const clash =
    trimmed !== '' && trimmed.toLowerCase() !== initial.name.trim().toLowerCase()
      ? takenNames.find((n) => n.trim().toLowerCase() === trimmed.toLowerCase())
      : undefined
  const taken = clash !== undefined
  return (
    <form
      aria-label="View name and description"
      className={narrow ? 'index-viewbar__form index-viewbar__form--narrow' : 'index-viewbar__form'}
      onSubmit={(event) => {
        event.preventDefault()
        if (trimmed && !taken)
          onSubmit({ name: trimmed, description: description.trim() || undefined })
      }}
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || !dirty) return
        if ((event.target as HTMLElement).closest('[role="dialog"], [role="menu"]')) return
        event.stopPropagation()
        setConfirmDiscard(true)
      }}
    >
      <LeaveGuard dirty={dirty} samePage />
      <span aria-hidden hidden={narrow} className="index-viewbar__icon">
        <Layers size={16} />
      </span>
      <div className="index-viewbar__fields">
        <TextInput
          aria-label="View name"
          placeholder="Name this view"
          autoFocus
          maxLength={MAX_VIEW_NAME}
          value={name}
          onValueChange={setName}
        />
        {name.length >= MAX_VIEW_NAME - 10 && (
          <span className="index-viewbar__fine" aria-live="polite">
            {name.length} of {MAX_VIEW_NAME} characters
          </span>
        )}
        <TextInput
          aria-label="Description"
          placeholder="Add a description (optional)"
          maxLength={MAX_VIEW_DESCRIPTION}
          value={description}
          onValueChange={setDescription}
        />
        {note && <span className="index-viewbar__fine">{note}</span>}
        {taken && (
          <FormGroup>
            <FormGroup.Error role="alert">
              You already have a view called “{clash}”.
            </FormGroup.Error>
          </FormGroup>
        )}
      </div>
      <span className="index-viewbar__buttons">
        {onDelete && (
          <Button
            type="button"
            variant="invisible"
            size="small"
            onClick={() => setConfirmDelete(true)}
          >
            Delete view
          </Button>
        )}
        <Button type="button" variant="invisible" size="small" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" size="small" disabled={!trimmed || taken}>
          {editing.mode === 'create' ? 'Create view' : 'Save view'}
        </Button>
      </span>
      {onDelete && (
        <ConfirmAction
          open={confirmDelete}
          title="Delete this view?"
          body={`“${initial.name}” goes away from your views. The records in it are not affected.`}
          confirmLabel="Delete view"
          busy={false}
          onCancel={() => setConfirmDelete(false)}
          onConfirm={() => {
            setConfirmDelete(false)
            onDelete()
          }}
        />
      )}
      <ConfirmAction
        open={confirmDiscard}
        title="Discard your changes to this view?"
        body="The name and description you typed are lost."
        confirmLabel="Discard"
        cancelLabel="Keep editing"
        busy={false}
        onCancel={() => setConfirmDiscard(false)}
        onConfirm={() => {
          setConfirmDiscard(false)
          onCancel()
        }}
      />
    </form>
  )
}
