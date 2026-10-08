import type { FinanceMandate } from '../api/mandates'

type WindowFields = Pick<
  FinanceMandate,
  'authorization_ceiling_seconds' | 'authorization_ceiling_error'
>

export const PAYMENT_WINDOW_EXPLAINED =
  'A merchant can collect a signed payment until its window ends. Until it is collected, or confirmed unused after the window, the amount counts as outstanding.'

export const PAYMENT_WINDOW_MISCONFIGURED =
  'misconfigured on this instance, so no new payment is signed; ask an admin'

export function windowDuration(seconds: number): string {
  if (seconds % 3600 === 0) return `${seconds / 3600} h`
  if (seconds % 60 === 0) return `${seconds / 60} min`
  return `${seconds} s`
}

export function paymentWindowText(mandate: WindowFields): string | null {
  const seconds = mandate.authorization_ceiling_seconds
  if (typeof seconds === 'number') return `up to ${windowDuration(seconds)}`
  if (mandate.authorization_ceiling_error) return PAYMENT_WINDOW_MISCONFIGURED
  return null
}

export function PaymentWindowNote({ mandate }: { mandate: WindowFields }) {
  const text = paymentWindowText(mandate)
  if (text === null) return null
  return (
    <p role="note" aria-label="Payment window" className="tw:text-muted-foreground">
      {`Payment window for newly signed payments: ${text}. `}
      {typeof mandate.authorization_ceiling_seconds === 'number' && PAYMENT_WINDOW_EXPLAINED}
    </p>
  )
}
