import { ButtonInline } from '@keboola/design'
import { useId, useState, type ReactNode } from 'react'
import type { EffectiveLimits } from '../api/mandates'
import { money } from '../ui'

export interface LimitsPopoverProps {
  task: string
  limits: EffectiveLimits
}

function allowanceRows(limits: EffectiveLimits): [string, ReactNode][] {
  if (limits.allowance_frozen)
    return [['Spending Allowance', 'Frozen, the Funding User cannot spend']]
  return [
    [
      'Allowance left today',
      limits.allowance_remaining_today_usd === null
        ? 'No Spending Allowance set'
        : money(limits.allowance_remaining_today_usd),
    ],
    [
      'Allowance left this month',
      limits.allowance_remaining_month_usd === null
        ? 'No Spending Allowance set'
        : money(limits.allowance_remaining_month_usd),
    ],
  ]
}

export function limitRows(limits: EffectiveLimits): [string, ReactNode][] {
  const rows: [string, ReactNode][] = [
    ...allowanceRows(limits),
    [
      'Mandate cap per purchase',
      limits.per_purchase_cap_usd === null ? 'None' : money(limits.per_purchase_cap_usd),
    ],
    ['Wallet limit per purchase', money(limits.wallet_max_purchase_usd)],
    ['Merchant limits', 'Each Merchant’s limits apply when the agent buys from it'],
    [
      'Available in the wallet',
      limits.wallet_available_usd === null
        ? 'Unknown, the wallet has no ledger entries yet'
        : money(limits.wallet_available_usd),
    ],
  ]
  if (limits.wallet_status)
    rows.push([
      'Agent Wallet',
      limits.wallet_status === 'frozen' ? 'Wallet is frozen' : 'Wallet is active',
    ])
  return rows
}

export function LimitsPopover({ task, limits }: LimitsPopoverProps) {
  const [open, setOpen] = useState(false)
  const panelId = useId()
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <ButtonInline
        type="button"
        color="dark"
        className="tw:underline tw:decoration-dotted"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((value) => !value)}
      >
        Also limited by…
      </ButtonInline>
      {open && (
        <div
          id={panelId}
          role="note"
          aria-label={`Limits on ${task}`}
          className="tw:flex tw:flex-col tw:gap-1 tw:text-sm"
        >
          <p className="tw:text-muted-foreground">
            Mandate remaining is headroom on this mandate, not guaranteed spending power. A purchase
            must also fit every limit below.
          </p>
          <dl className="tw:grid tw:grid-cols-[auto_1fr] tw:gap-x-3 tw:gap-y-1">
            {limitRows(limits).map(([label, value]) => (
              <div key={label} className="tw:contents">
                <dt className="tw:text-muted-foreground">{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
    </div>
  )
}
