import { Button, FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { paramFields, paramHelp, paramValues, type ParamField } from '../job-params/jobParams'
import type { DataAppJob } from './types'

const UNSET = ' not set'

function choices(field: ParamField): { value: string; label: string }[] {
  const listed =
    field.kind === 'yesno'
      ? [
          { value: 'true', label: 'Yes' },
          { value: 'false', label: 'No' },
        ]
      : field.options.map((word) => ({ value: word, label: word }))
  return field.required ? listed : [{ value: UNSET, label: 'Not set' }, ...listed]
}

function ParamInput({
  field,
  value,
  disabled,
  onChange,
}: {
  field: ParamField
  value: string
  disabled: boolean
  onChange: (value: string) => void
}) {
  const id = `job-param-${field.name}`
  if (field.kind === 'yesno' || field.kind === 'choice')
    return (
      <Select
        aria-label={field.label}
        items={choices(field)}
        value={value || (field.required ? undefined : UNSET)}
        disabled={disabled}
        onValueChange={(next) => onChange(next === UNSET ? '' : String(next))}
      />
    )
  if (field.kind === 'list' || field.kind === 'json')
    return <Textarea id={id} value={value} onValueChange={onChange} disabled={disabled} />
  return (
    <TextInput
      id={id}
      type={field.kind === 'date' ? 'date' : 'text'}
      inputMode={field.kind === 'number' || field.kind === 'integer' ? 'decimal' : undefined}
      value={value}
      onValueChange={onChange}
      disabled={disabled}
    />
  )
}

const PARAMS_BODY =
  'The job gets these params in /data/params.json and as AGNES_JOB_PARAM_ variables. They are not secret: the run keeps them and shows them in its history.'

export function JobRunDialog({
  job,
  busy,
  error,
  onRun,
  onClose,
  title,
  lead,
  runLabel = 'Run',
}: {
  job: DataAppJob
  busy: boolean
  error?: string
  onRun: (params: Record<string, unknown>) => void
  onClose: () => void
  title?: string
  lead?: string
  runLabel?: string
}) {
  const fields = paramFields(job.params)
  const [texts, setTexts] = useState<Record<string, string>>({})
  const missing = fields.filter((field) => field.required && !(texts[field.name] ?? '').trim())
  return (
    <DialogShell
      open
      title={title ?? `Run ${job.name}`}
      body={lead ? `${lead} ${PARAMS_BODY}` : PARAMS_BODY}
      initialFocusId={fields[0] ? `job-param-${fields[0].name}` : undefined}
      error={error}
      dirty={Object.values(texts).some(Boolean)}
      onDismiss={onClose}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={busy || missing.length > 0}
            disabledReason={
              missing.length > 0
                ? `Fill in ${missing.map((field) => field.label).join(', ')}.`
                : undefined
            }
            onClick={() => onRun(paramValues(fields, texts))}
          >
            {busy ? 'Starting…' : runLabel}
          </Button>
        </>
      }
    >
      {fields.map((field) => (
        <FormGroup key={field.name}>
          <Label htmlFor={`job-param-${field.name}`}>{field.label}</Label>
          <ParamInput
            field={field}
            value={texts[field.name] ?? ''}
            disabled={busy}
            onChange={(value) => setTexts((current) => ({ ...current, [field.name]: value }))}
          />
          <FormGroup.Help>{paramHelp(field)}</FormGroup.Help>
        </FormGroup>
      ))}
    </DialogShell>
  )
}
