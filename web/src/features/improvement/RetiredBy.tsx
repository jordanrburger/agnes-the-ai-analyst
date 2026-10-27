import { AppLink } from '../../patterns'
import { proposalPath } from './paths'
import type { ItemDetail } from './types'

type Retirement = NonNullable<ItemDetail['retirement']>

export function RetiredBy({ retirement }: { retirement: Retirement }) {
  const who = retirement.retired_by_name ?? 'Someone'
  if (!retirement.proposal_id) return <>{who}</>
  return (
    <>
      {who} via <AppLink href={proposalPath(retirement.proposal_id)}>its proposal</AppLink>
    </>
  )
}
