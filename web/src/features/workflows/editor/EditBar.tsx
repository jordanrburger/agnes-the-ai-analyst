import { Button } from '@keboola/design'
import { Redo2Icon, Undo2Icon } from '@keboola/design/icons'
import { IconButton } from '../../../patterns'

export function EditBar({
  canUndo,
  canRedo,
  saving,
  saveBlocked,
  onUndo,
  onRedo,
  onCancel,
  onSave,
}: {
  canUndo: boolean
  canRedo: boolean
  saving: boolean
  saveBlocked: string | null
  onUndo: () => void
  onRedo: () => void
  onCancel: () => void
  onSave: () => void
}) {
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
      <IconButton
        label="Undo"
        variant="invisible"
        size="icon-sm"
        disabledReason={canUndo ? undefined : 'Nothing to undo.'}
        onClick={onUndo}
      >
        <Undo2Icon aria-hidden size={16} />
      </IconButton>
      <IconButton
        label="Redo"
        variant="invisible"
        size="icon-sm"
        disabledReason={canRedo ? undefined : 'Nothing to redo.'}
        onClick={onRedo}
      >
        <Redo2Icon aria-hidden size={16} />
      </IconButton>
      <Button type="button" variant="invisible" size="small" onClick={onCancel}>
        Cancel
      </Button>
      <Button type="button" size="small" disabledReason={saveBlocked ?? undefined} onClick={onSave}>
        {saving ? 'Saving…' : 'Save as a new version'}
      </Button>
    </span>
  )
}
