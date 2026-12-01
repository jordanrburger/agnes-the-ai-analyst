import { FieldItem, FormGroup, HelpBlock, TextInput } from '@keboola/design'
import { useState } from 'react'
import { StatusMark } from '../../../patterns'
import type { CustomFieldProps, FormField } from '../../../patterns/FormPage'
import { currencySymbol, formatAmountInput, parseAmountInput } from '../../../patterns/numberFormat'
import { stepBudgetStatus, type StepBudgetContext } from './stepBudget'

const NOT_AN_AMOUNT = 'Type an amount in USD, such as 0.50. Nothing changes until you do.'

export function budgetAmount(text: string): number | null | 'invalid' {
  if (text.trim() === '') return null
  const amount = parseAmountInput(text)
  return amount !== null && amount > 0 ? amount : 'invalid'
}

function shown(text: string): string {
  const amount = budgetAmount(text)
  return typeof amount === 'number' ? formatAmountInput(amount) : text
}

function StepBudgetEditor({
  label,
  help,
  value,
  onChange,
  context,
}: CustomFieldProps & { context: StepBudgetContext }) {
  const [typing, setTyping] = useState<string | null>(null)
  const amount = budgetAmount(value)
  const status = stepBudgetStatus(typeof amount === 'number' ? amount : null, context)
  return (
    <FieldItem label={label} help={help}>
      {(control) => (
        <span className="tw:flex tw:flex-col tw:gap-1">
          <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-2 tw:gap-y-1">
            <TextInput
              {...control}
              className="tw:w-32"
              prefix={currencySymbol('USD')}
              inputMode="decimal"
              autoComplete="off"
              value={typing ?? shown(value)}
              placeholder={status.placeholder}
              onFocus={() => setTyping(shown(value))}
              onBlur={() => setTyping(null)}
              onValueChange={(next: string) => {
                setTyping(next)
                onChange(next)
              }}
            />
            <span className="tw:text-sm tw:text-muted-foreground">{status.beside}</span>
          </span>
          {amount === 'invalid' && <FormGroup.Error>{NOT_AN_AMOUNT}</FormGroup.Error>}
          {status.warning && (
            <HelpBlock state="warning" className="tw:flex tw:items-start tw:gap-1">
              <StatusMark tone="needs-you" bare />
              <span>{status.warning}</span>
            </HelpBlock>
          )}
        </span>
      )}
    </FieldItem>
  )
}

export function stepBudgetField(spec: {
  name: string
  label: string
  help: string
  problems: readonly string[]
  context: StepBudgetContext
}): FormField {
  return {
    kind: 'custom',
    name: spec.name,
    label: spec.label,
    help: spec.help,
    problems: spec.problems,
    render: (field) => <StepBudgetEditor {...field} context={spec.context} />,
  }
}
