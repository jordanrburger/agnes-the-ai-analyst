import { Button, FormGroup, Label } from '@keboola/design'
import { useState } from 'react'
import type { Merchant, MerchantStatusBody } from '../api/merchants'
import { REASON_MAX } from '../ui'

export interface LimitsFormProps {
  merchant: Merchant
  busy: boolean
  error: string | null
  onSubmit: (body: MerchantStatusBody) => void
}

export function LimitsForm({ merchant, busy, error, onSubmit }: LimitsFormProps) {
  const [daily, setDaily] = useState(merchant.daily_usd ?? '')
  const [monthly, setMonthly] = useState(merchant.monthly_usd ?? '')
  const [reason, setReason] = useState('')
  const ready = daily.trim() !== '' && monthly.trim() !== '' && reason.trim().length <= REASON_MAX

  const submit = () => {
    const why = reason.trim()
    onSubmit({
      status: 'promoted',
      daily_usd: daily.trim(),
      monthly_usd: monthly.trim(),
      ...(why ? { reason: why } : {}),
    })
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p>
        These limits apply to all agents together and come on top of the usual limits: a purchase
        must also fit the Spending Allowance, the Spending Mandate and the wallet balance.
      </p>
      <FormGroup>
        <Label htmlFor="wallet-merchant-daily">
          Daily limit (USD) <Label.Required />
        </Label>
        <FormGroup.TextInput
          id="wallet-merchant-daily"
          inputMode="decimal"
          autoComplete="off"
          value={daily}
          onValueChange={setDaily}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="wallet-merchant-monthly">
          Monthly limit (USD) <Label.Required />
        </Label>
        <FormGroup.TextInput
          id="wallet-merchant-monthly"
          inputMode="decimal"
          autoComplete="off"
          value={monthly}
          onValueChange={setMonthly}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="wallet-merchant-limits-reason">Reason (optional)</Label>
        <FormGroup.Textarea
          id="wallet-merchant-limits-reason"
          value={reason}
          maxLength={REASON_MAX}
          onValueChange={setReason}
        />
      </FormGroup>
      {error && (
        <p role="alert" className="tw:text-destructive">
          {error}
        </p>
      )}
      <Button
        type="button"
        variant="primary"
        disabled={busy}
        disabledReason={
          ready
            ? undefined
            : reason.trim().length > REASON_MAX
              ? `Keep the reason under ${REASON_MAX} characters.`
              : 'Enter the daily and monthly limits.'
        }
        onClick={submit}
      >
        Save merchant limits
      </Button>
    </div>
  )
}
