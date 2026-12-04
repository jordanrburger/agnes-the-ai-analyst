import type { AccessView } from '../api/access'
import { AsOf } from '../ui'
import { balanceFacts } from './model'
import { useBrand } from '../../../brand'

export const paidStatement = (brand: string) =>
  `Already paid; revoking stops all calls through ${brand}, the credit is not refunded.`

export function AtStake({ access }: { access: AccessView }) {
  const brand = useBrand()
  const facts = balanceFacts(access)
  return (
    <span role="group" aria-label="What is at stake" className="tw:flex tw:flex-col tw:gap-1">
      <strong>What is at stake</strong>
      <span>
        Prepaid credit at the merchant: <span>{facts.text}</span>
      </span>
      {facts.observedAt && <AsOf at={facts.observedAt} />}
      <span>{paidStatement(brand.full)}</span>
    </span>
  )
}
