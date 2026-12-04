import { FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useId, type ReactNode } from 'react'
import { TASK_EXAMPLE, type BudgetField, type BudgetForm } from '../agent-settings/spendingModel'

const PERIODS = [
  { value: 'none', label: 'One-off' },
  { value: 'monthly', label: 'Monthly, resets each month' },
]

export type FieldErrors = Partial<Record<BudgetField | 'period', string>>

function Field({
  label,
  help,
  error,
  children,
}: {
  label: string
  help?: ReactNode
  error?: string
  children: (id: string) => ReactNode
}) {
  const id = useId()
  return (
    <FormGroup state={error ? 'error' : 'default'}>
      <Label htmlFor={id}>{label}</Label>
      {children(id)}
      {error ? <FormGroup.Error role="alert">{error}</FormGroup.Error> : null}
      {help && <FormGroup.Help>{help}</FormGroup.Help>}
    </FormGroup>
  )
}

export function BudgetFields({
  form,
  creating,
  errors,
  onChange,
}: {
  form: BudgetForm
  creating: boolean
  errors: FieldErrors
  onChange: (next: BudgetForm) => void
}) {
  const periodId = useId()
  return (
    <div className="agent-panel-compact__fields">
      <Field label="Amount in USD" error={errors.amount}>
        {(id) => (
          <TextInput
            id={id}
            value={form.amount}
            inputMode="decimal"
            placeholder={creating ? 'e.g. 5.00' : undefined}
            autoComplete="off"
            onValueChange={(amount) => onChange({ ...form, amount })}
          />
        )}
      </Field>
      {creating ? (
        <FormGroup state={errors.period ? 'error' : 'default'}>
          <Label id={periodId}>Period</Label>
          <Select
            aria-labelledby={periodId}
            items={PERIODS}
            value={form.period}
            onValueChange={(value) =>
              onChange({ ...form, period: value === 'monthly' ? 'monthly' : 'none' })
            }
          />
          {errors.period ? <FormGroup.Error role="alert">{errors.period}</FormGroup.Error> : null}
        </FormGroup>
      ) : null}
      <Field label="Expires" error={errors.expires}>
        {(id) => (
          <TextInput
            id={id}
            type="date"
            value={form.expires}
            onValueChange={(expires) => onChange({ ...form, expires })}
          />
        )}
      </Field>
      <Field label="Cap per purchase in USD, optional" error={errors.cap}>
        {(id) => (
          <TextInput
            id={id}
            value={form.cap}
            inputMode="decimal"
            placeholder="No cap"
            autoComplete="off"
            onValueChange={(cap) => onChange({ ...form, cap })}
          />
        )}
      </Field>
      <Field
        label="What it is for"
        error={errors.task}
        help={
          creating
            ? 'Name what is bought and from whom or why. The agent can only spend on what this describes.'
            : 'Name what is bought and from whom or why. Purchases already being paid are not affected.'
        }
      >
        {(id) => (
          <TextInput
            id={id}
            value={form.task}
            maxLength={2000}
            placeholder={creating ? `e.g. ${TASK_EXAMPLE}` : undefined}
            autoComplete="off"
            onValueChange={(task) => onChange({ ...form, task })}
          />
        )}
      </Field>
    </div>
  )
}
