import { FormGroup, HelpBlock, Label, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { StatusMark } from '../../patterns'
import {
  currencySymbol,
  formatAmountInput,
  formatUsd,
  parseAmountInput,
} from '../../patterns/numberFormat'

export const RUN_BUDGET_MIN = 0.01
export const RUN_BUDGET_MAX = 10000

export const BUDGET_INVALID = `Type an amount from ${formatUsd(RUN_BUDGET_MIN)} to ${formatUsd(RUN_BUDGET_MAX)}.`

export function runBudget(text: string): number | null | 'invalid' {
  if (text.trim() === '') return null
  const amount = parseAmountInput(text)
  if (amount === null || amount < RUN_BUDGET_MIN || amount > RUN_BUDGET_MAX) return 'invalid'
  return Math.round(amount * 100) / 100
}

export function RunBudgetField({
  value,
  onChange,
  estimate,
  instanceDefault,
}: {
  value: string
  onChange: (next: string) => void
  estimate: number
  instanceDefault: number
}) {
  const [typing, setTyping] = useState<string | null>(null)
  const id = useId()
  const amount = runBudget(value)
  const shown = typeof amount === 'number' ? formatAmountInput(amount) : value
  const effective = amount === null ? instanceDefault : amount
  const short = typeof effective === 'number' && effective < estimate
  return (
    <FormGroup>
      <Label htmlFor={id}>Stops at</Label>
      <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-2 tw:gap-y-1">
        <TextInput
          id={id}
          className="tw:w-32"
          prefix={currencySymbol('USD')}
          inputMode="decimal"
          autoComplete="off"
          placeholder={formatAmountInput(instanceDefault)}
          aria-describedby={`${id}-help`}
          value={typing ?? shown}
          onFocus={() => setTyping(shown)}
          onBlur={() => setTyping(null)}
          onValueChange={(next: string) => {
            setTyping(next)
            onChange(next)
          }}
        />
        <span className="tw:text-sm tw:text-muted-foreground">
          Default {formatUsd(instanceDefault)}
        </span>
      </span>
      <HelpBlock id={`${id}-help`}>The run stops once its cost reaches this.</HelpBlock>
      {amount === 'invalid' && <FormGroup.Error role="alert">{BUDGET_INVALID}</FormGroup.Error>}
      {short && (
        <HelpBlock state="warning" className="tw:flex tw:items-start tw:gap-1">
          <StatusMark tone="needs-you" bare />
          <span>
            Below the estimated {formatUsd(estimate)}: the run will likely stop before every
            question is answered.
          </span>
        </HelpBlock>
      )}
    </FormGroup>
  )
}
