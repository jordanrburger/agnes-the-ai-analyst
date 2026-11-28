import { Button, Combobox, FormGroup, Label, RadioGroup } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useId, useMemo } from 'react'
import { Note, StateView } from '../../patterns'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { peopleApi, unitsKey } from '../people/api'
import { flattenUnits, isAgentLed, unitLabel } from '../people/model'
import type { UnitChoice, UnitGroupPreview } from './api'
import { previewText, unitProblem } from './unitGroups'

interface UnitOption {
  label: string
  path: string[]
}

export interface UnitSourceProps {
  path: string[] | null
  includeBelow: boolean
  mode: 'create' | 'change'
  disabled?: boolean
  error?: string
  loadPreview: (choice: UnitChoice) => Promise<UnitGroupPreview>
  onChange: (path: string[] | null, includeBelow: boolean) => void
  inputId?: string
}

export function UnitSource({
  path,
  includeBelow,
  mode,
  disabled,
  error,
  loadPreview,
  onChange,
  inputId,
}: UnitSourceProps) {
  const generated = useId()
  const fieldId = inputId ?? generated
  const units = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units })
  const options = useMemo<UnitOption[]>(
    () =>
      flattenUnits(units.data?.units ?? [])
        .filter((unit) => !isAgentLed(unit))
        .map((unit) => ({ label: unitLabel(unit.unit_path), path: unit.unit_path })),
    [units.data],
  )
  const selected = path ? (options.find((o) => o.label === unitLabel(path)) ?? null) : null
  const preview = useQuery({
    queryKey: ['admin-access-unit-preview', path, includeBelow],
    queryFn: () => loadPreview({ path: path ?? [], includeBelow }),
    enabled: path !== null,
    retry: false,
  })
  const previewProblem = preview.isError ? unitProblem(preview.error) : undefined

  if (units.isError)
    return (
      <StateView
        state="failed"
        message="The units could not be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void units.refetch()}>
            Try again
          </Button>
        }
      />
    )
  if (units.isPending) return <StateView state="loading" message="Loading units" />
  if (options.length === 0)
    return (
      <StateView
        state="empty"
        message="The directory has no units yet. Import the directory first."
      />
    )

  const shownError = error ?? previewProblem?.message
  return (
    <>
      <FormGroup>
        <Label htmlFor={fieldId}>Unit</Label>
        <Combobox<UnitOption>
          id={fieldId}
          placeholder="Pick a unit"
          items={options}
          value={selected}
          allowClear={false}
          disabled={disabled}
          filter={(option, query) => matchesAllTerms(option.label, query)}
          itemToStringLabel={(option) => option.label}
          isItemEqualToValue={(a, b) => a.label === b.label}
          empty="No unit matches that search."
          onValueChange={(next) => {
            if (next) onChange(next.path, includeBelow)
          }}
        />
        {shownError && <FormGroup.Error role="alert">{shownError}</FormGroup.Error>}
      </FormGroup>
      <RadioGroup<'below' | 'only'>
        orientation="vertical"
        aria-label="Which units count"
        value={includeBelow ? 'below' : 'only'}
        disabled={disabled}
        onValueChange={(next) => onChange(path, next === 'below')}
      >
        <RadioGroup.Item value="below">This unit and everything below it</RadioGroup.Item>
        <RadioGroup.Item value="only">This unit only</RadioGroup.Item>
      </RadioGroup>
      {path && preview.isPending && <StateView state="loading" message="Checking who is there" />}
      {preview.data && <Note tone="neutral">{previewText(preview.data, mode)}</Note>}
    </>
  )
}
