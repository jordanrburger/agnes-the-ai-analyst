import { Button } from '@keboola/design'
import { Redo2Icon, Undo2Icon } from '@keboola/design/icons'
import { useState } from 'react'
import { IconButton, OverflowMenu, type OverflowMenuItem } from '../../../patterns'
import { YamlView, type YamlControls } from './YamlView'

export type EditBarFold = 'none' | 'yaml' | 'all'

export function EditBar({
  canUndo,
  canRedo,
  saving,
  saveBlocked,
  yaml,
  fold = 'none',
  onUndo,
  onRedo,
  onCancel,
  onSave,
  onSettings,
  commit = true,
}: {
  canUndo: boolean
  canRedo: boolean
  saving: boolean
  saveBlocked: string | null
  yaml?: YamlControls
  fold?: EditBarFold
  onUndo: () => void
  onRedo: () => void
  onCancel: () => void
  onSave: () => void
  onSettings?: () => void
  commit?: boolean
}) {
  const [showing, setShowing] = useState(false)
  const showYaml = () => {
    yaml?.flush()
    setShowing(true)
  }
  const undoBlocked = canUndo ? undefined : 'Nothing to undo.'
  const redoBlocked = canRedo ? undefined : 'Nothing to redo.'
  const more: OverflowMenuItem[] = []
  if (onSettings) more.push({ label: 'Workflow settings', onSelect: onSettings })
  if (fold === 'all') {
    more.push(
      { label: 'Undo', onSelect: onUndo, disabled: !canUndo, disabledReason: undoBlocked },
      { label: 'Redo', onSelect: onRedo, disabled: !canRedo, disabledReason: redoBlocked },
    )
  }
  if (fold !== 'none' && yaml) more.push({ label: 'Show as YAML', onSelect: showYaml })
  if (fold !== 'none' && yaml?.editAsYaml) {
    more.push({
      label: 'Edit as YAML',
      onSelect: yaml.editAsYaml,
      disabled: Boolean(yaml.blocked),
      disabledReason: yaml.blocked ?? undefined,
    })
  }
  return (
    <span data-avoid-pill className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
      {fold !== 'all' && (
        <>
          <IconButton
            label="Undo"
            variant="invisible"
            size="icon-sm"
            disabledReason={undoBlocked}
            onClick={onUndo}
          >
            <Undo2Icon aria-hidden size={16} />
          </IconButton>
          <IconButton
            label="Redo"
            variant="invisible"
            size="icon-sm"
            disabledReason={redoBlocked}
            onClick={onRedo}
          >
            <Redo2Icon aria-hidden size={16} />
          </IconButton>
        </>
      )}
      {fold === 'none' && yaml && (
        <Button type="button" variant="invisible" size="small" onClick={showYaml}>
          Show as YAML
        </Button>
      )}
      {fold === 'none' && yaml?.editAsYaml && (
        <Button
          type="button"
          variant="invisible"
          size="small"
          disabledReason={yaml.blocked ?? undefined}
          onClick={yaml.editAsYaml}
        >
          Edit as YAML
        </Button>
      )}
      <OverflowMenu label="More editing actions" variant="invisible" items={more} />
      {commit && (
        <>
          <Button type="button" variant="invisible" size="small" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            type="button"
            size="small"
            disabledReason={saveBlocked ?? undefined}
            onClick={onSave}
          >
            {saving ? 'Saving…' : 'Save as a new version'}
          </Button>
        </>
      )}
      {showing && yaml ? <YamlView controls={yaml} onClose={() => setShowing(false)} /> : null}
    </span>
  )
}
