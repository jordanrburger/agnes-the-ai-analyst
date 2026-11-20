import { Button } from '@keboola/design'
import { useEffect, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import type { UnitChoice, UnitGroupPreview, UnitGroupRepointed } from './api'
import { sameChoice, unitProblem } from './unitGroups'
import { UnitSource } from './UnitSource'

export interface ChangeUnitDialogProps {
  open: boolean
  groupName: string
  current: UnitChoice
  preview: (choice: UnitChoice) => Promise<UnitGroupPreview>
  save: (choice: UnitChoice) => Promise<UnitGroupRepointed>
  onSaved: (result: UnitGroupRepointed) => void
  onClose: () => void
}

export function ChangeUnitDialog({
  open,
  groupName,
  current,
  preview,
  save,
  onSaved,
  onClose,
}: ChangeUnitDialogProps) {
  const [path, setPath] = useState<string[] | null>(current.path)
  const [includeBelow, setIncludeBelow] = useState(current.includeBelow)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()
  const [unitError, setUnitError] = useState<string | undefined>()

  useEffect(() => {
    if (!open) return
    setPath(current.path)
    setIncludeBelow(current.includeBelow)
    setError(undefined)
    setUnitError(undefined)
  }, [open, current.path, current.includeBelow])

  const choice = path ? { path, includeBelow } : null
  const unchanged = sameChoice(choice, current)

  const submit = async () => {
    if (busy || !choice || unchanged) return
    setBusy(true)
    setError(undefined)
    setUnitError(undefined)
    try {
      const result = await save(choice)
      onSaved(result)
      onClose()
    } catch (failure) {
      const problem = unitProblem(failure)
      if (problem.field === 'unit') setUnitError(problem.message)
      else setError(problem.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <DialogShell
      open={open}
      title="Change unit"
      body={`Members of ${groupName} follow the directory. People in the new part of the tree join and the others leave as soon as you save.`}
      error={error}
      dirty={!unchanged}
      onDismiss={busy ? () => {} : onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={busy}
            disabledReason={
              !choice
                ? 'Pick a unit.'
                : unchanged
                  ? 'Pick a different unit or setting first.'
                  : undefined
            }
            onClick={() => void submit()}
          >
            {busy ? 'Saving…' : 'Change unit'}
          </Button>
        </>
      }
    >
      <UnitSource
        path={path}
        includeBelow={includeBelow}
        mode="change"
        disabled={busy}
        error={unitError}
        loadPreview={preview}
        onChange={(next, below) => {
          setPath(next)
          setIncludeBelow(below)
          setUnitError(undefined)
        }}
      />
    </DialogShell>
  )
}
