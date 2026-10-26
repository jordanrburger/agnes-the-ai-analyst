import { AppLink, FactList } from '../../patterns'
import { ACTION_LABELS, label } from './format'
import { retireConsequence } from './item-open-proposals'
import { proposalPath } from './paths'
import type { ItemOpenProposal } from './types'

export function RetireOpenProposals({ proposals }: { proposals: readonly ItemOpenProposal[] }) {
  if (proposals.length === 0) return null
  return (
    <FactList
      layout="columns"
      label="Open proposals on this item"
      facts={proposals.map((proposal) => ({
        key: proposal.id,
        label: label(ACTION_LABELS, proposal.action),
        value: (
          <>
            <AppLink href={proposalPath(proposal.id)}>{proposal.title}</AppLink>.{' '}
            {retireConsequence(proposal)}
          </>
        ),
      }))}
    />
  )
}
