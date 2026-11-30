import {
  Button,
  Checkbox,
  FormGroup,
  Label,
  RadioGroup,
  Textarea,
  TextInput,
} from '@keboola/design'
import { useEffect, useId, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import type { UnitChoice, UnitGroupPreview } from './api'
import { OWNED_TERM } from './groups'
import { unitProblem } from './unitGroups'
import { UnitSource } from './UnitSource'

const GROUP_NAME_MAX_LENGTH = 120

export interface GroupDialogProps {
  open: boolean
  mode: 'create' | 'rename'
  initial: { name: string; description: string }
  nameLocked?: boolean
  offerOwned?: boolean
  offerUnit?: { loadPreview: (choice: UnitChoice) => Promise<UnitGroupPreview> }
  onSave: (values: {
    name: string
    description: string
    owned: boolean
    unit?: UnitChoice
  }) => Promise<void>
  onClose: () => void
}

export function GroupDialog({
  open,
  mode,
  initial,
  nameLocked,
  offerOwned,
  offerUnit,
  onSave,
  onClose,
}: GroupDialogProps) {
  const nameId = useId()
  const descriptionId = useId()
  const [name, setName] = useState(initial.name)
  const [description, setDescription] = useState(initial.description)
  const [owned, setOwned] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()
  const [fromUnit, setFromUnit] = useState(false)
  const [unit, setUnit] = useState<UnitChoice | null>(null)
  const [includeBelow, setIncludeBelow] = useState(true)
  const [unitError, setUnitError] = useState<string | undefined>()
  const [nameError, setNameError] = useState<string | undefined>()
  const unitMode = mode === 'create' && offerUnit !== undefined && fromUnit

  useEffect(() => {
    if (!open) return
    setName(initial.name)
    setDescription(initial.description)
    setOwned(false)
    setError(undefined)
    setFromUnit(false)
    setUnit(null)
    setIncludeBelow(true)
    setUnitError(undefined)
    setNameError(undefined)
  }, [open, initial.name, initial.description])

  const save = async () => {
    if (busy || name.trim() === '' || (unitMode && !unit)) return
    const wanted = name.trim()
    if (wanted !== initial.name && Array.from(wanted).length > GROUP_NAME_MAX_LENGTH) {
      setNameError(`A group name is at most ${GROUP_NAME_MAX_LENGTH} characters.`)
      return
    }
    setBusy(true)
    setError(undefined)
    setUnitError(undefined)
    setNameError(undefined)
    try {
      await onSave({
        name: name.trim(),
        description: description.trim(),
        owned,
        unit: unitMode && unit ? { path: unit.path, includeBelow } : undefined,
      })
      onClose()
    } catch (failure) {
      if (unitMode) {
        const problem = unitProblem(failure)
        if (problem.field === 'unit') setUnitError(problem.message)
        else if (problem.field === 'name') setNameError(problem.message)
        else setError(problem.message)
      } else setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setBusy(false)
    }
  }

  return (
    <DialogShell
      open={open}
      title={mode === 'create' ? 'New group' : 'Edit group'}
      error={error}
      initialFocusId={nameLocked ? descriptionId : nameId}
      onDismiss={busy ? () => {} : onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={busy}
            disabledReason={
              name.trim() === ''
                ? 'Enter a group name.'
                : unitMode && !unit
                  ? 'Pick a unit.'
                  : undefined
            }
            onClick={() => void save()}
          >
            {busy ? 'Saving…' : mode === 'create' ? 'Create group' : 'Save'}
          </Button>
        </>
      }
    >
      {offerUnit && mode === 'create' ? (
        <RadioGroup<'ordinary' | 'unit'>
          orientation="vertical"
          aria-label="Where the members come from"
          value={fromUnit ? 'unit' : 'ordinary'}
          disabled={busy}
          onValueChange={(next) => setFromUnit(next === 'unit')}
        >
          <RadioGroup.Item value="ordinary" description="You add and remove the members yourself.">
            Ordinary group
          </RadioGroup.Item>
          <RadioGroup.Item
            value="unit"
            description="Members are the people in a unit of the directory, kept up to date for you."
          >
            From a unit
          </RadioGroup.Item>
        </RadioGroup>
      ) : null}
      <FormGroup>
        <Label htmlFor={nameId}>Name</Label>
        <TextInput
          id={nameId}
          value={name}
          disabled={nameLocked}
          onValueChange={(next) => {
            setName(next)
            setNameError(undefined)
          }}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
              event.preventDefault()
              void save()
            }
          }}
        />
        {nameError && <FormGroup.Error role="alert">{nameError}</FormGroup.Error>}
      </FormGroup>
      <FormGroup>
        <Label htmlFor={descriptionId}>Description</Label>
        <Textarea
          id={descriptionId}
          minRows={2}
          maxRows={5}
          value={description}
          onValueChange={setDescription}
        />
      </FormGroup>
      {unitMode && offerUnit ? (
        <UnitSource
          path={unit?.path ?? null}
          includeBelow={includeBelow}
          mode="create"
          disabled={busy}
          error={unitError}
          loadPreview={offerUnit.loadPreview}
          onChange={(path, below) => {
            setUnit(path ? { path, includeBelow: below } : null)
            setIncludeBelow(below)
            setUnitError(undefined)
          }}
        />
      ) : null}
      {offerOwned && mode === 'create' && !unitMode ? (
        <Checkbox
          checked={owned}
          disabled={busy}
          description="Only you change this group; other admins must confirm a change."
          onCheckedChange={(checked: boolean) => setOwned(checked)}
        >
          {OWNED_TERM}
        </Checkbox>
      ) : null}
    </DialogShell>
  )
}
