import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useEffect, useId, useState } from 'react'
import { DialogShell, formatUsd } from '../../patterns'
import type { DailyBudget } from './types'

export const MAX_TOPUP_USD = 10000

const PLAIN_AMOUNT = /^\d+(?:[.,]\d{1,4})?$/

export function parseAmount(text: string): number | null {
  const trimmed = text.trim()
  if (!PLAIN_AMOUNT.test(trimmed)) return null
  const value = Number(trimmed.replace(',', '.'))
  return value > 0 && value <= MAX_TOPUP_USD ? value : null
}

const AMOUNT_HINT = `Enter an amount above 0 and at most ${formatUsd(MAX_TOPUP_USD, 0)}, in digits without thousands separators, such as 1500 or 12.50.`

export function TopupDialog({
  name,
  budget,
  open,
  busy,
  error,
  onCancel,
  onRemove,
  onSubmit,
}: {
  name: string
  budget: DailyBudget | undefined
  open: boolean
  busy: boolean
  error?: string
  onCancel: () => void
  onRemove: () => void
  onSubmit: (amount: number, reason: string | null) => void
}) {
  const amountId = useId()
  const reasonId = useId()
  const current = budget?.topup
  const initialAmount = current ? String(current.amount_usd) : ''
  const initialReason = current?.reason ?? ''
  const [amount, setAmount] = useState(initialAmount)
  const [reason, setReason] = useState(initialReason)
  useEffect(() => {
    if (!open) return
    setAmount(initialAmount)
    setReason(initialReason)
  }, [open, initialAmount, initialReason])
  const parsed = parseAmount(amount)
  const invalid = amount.trim() !== '' && parsed === null
  const cap = budget?.daily_cap_usd ?? 0
  return (
    <DialogShell
      open={open}
      title={current ? `Change extra budget for ${name}` : `Add extra budget for ${name}`}
      body={`Everyone gets ${formatUsd(cap)} a day for chat and the agent runs they start. What you add counts on top of it for the rest of today and ends at midnight UTC; it replaces an amount added earlier today.`}
      initialFocusId={amountId}
      error={error}
      onDismiss={onCancel}
      dirty={amount !== initialAmount || reason !== initialReason}
      actions={
        <>
          {current && (
            <Button variant="danger" onClick={onRemove} disabled={busy}>
              Remove extra budget
            </Button>
          )}
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={busy}
            disabledReason={parsed === null ? AMOUNT_HINT : undefined}
            onClick={() => parsed !== null && onSubmit(parsed, reason.trim() || null)}
          >
            {busy ? 'Saving…' : current ? 'Save' : 'Add extra budget'}
          </Button>
        </>
      }
    >
      <FormGroup state={invalid ? 'error' : 'default'}>
        <Label htmlFor={amountId}>Amount (USD)</Label>
        <TextInput
          id={amountId}
          value={amount}
          inputMode="decimal"
          placeholder="e.g. 30"
          autoComplete="off"
          onValueChange={setAmount}
        />
        {invalid && <FormGroup.Error role="alert">{AMOUNT_HINT}</FormGroup.Error>}
      </FormGroup>
      <FormGroup>
        <Label htmlFor={reasonId}>Reason (optional)</Label>
        <TextInput
          id={reasonId}
          value={reason}
          maxLength={500}
          placeholder="e.g. Month-end close"
          onValueChange={setReason}
        />
      </FormGroup>
    </DialogShell>
  )
}
