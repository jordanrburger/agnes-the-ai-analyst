import type { AccessView } from '../api/access'
import { AsOf } from '../ui'
import { balanceFacts } from './model'

export const PAID_STATEMENT =
  'Already paid; revoking stops all calls through Agnes, the credit is not refunded.'

export function AtStake({ access }: { access: AccessView }) {
  const facts = balanceFacts(access)
  return (
    <span role="group" aria-label="What is at stake" className="tw:flex tw:flex-col tw:gap-1">
      <strong>What is at stake</strong>
      <span>
        Prepaid credit at the merchant: <span>{facts.text}</span>
      </span>
      {facts.observedAt && <AsOf at={facts.observedAt} />}
      <span>{PAID_STATEMENT}</span>
    </span>
  )
}
