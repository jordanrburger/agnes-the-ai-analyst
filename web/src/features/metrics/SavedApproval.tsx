import { FactList, Note, Timestamp, type Fact } from '../../patterns'
import { personLabel } from '../../patterns/personLabel'
import { StateBadge } from './columns'
import {
  ageLabel,
  approverLabel,
  asContractFields,
  contractAggregate,
  contractTable,
} from './state'
import type { ApprovalBlock } from './types'

const list = (values: readonly string[]) => (values.length > 0 ? values.join(', ') : 'None')

export function SavedApproval({ approval }: { approval: ApprovalBlock }) {
  const contract = asContractFields(approval.contract)
  const owner = approval.owner
  const facts: Fact[] = [
    { label: 'State', value: <StateBadge state={approval.state} /> },
    {
      label: 'Owner',
      value: owner ? personLabel({ id: owner.user_id, email: owner.email }) : 'No owner',
      title: owner?.email ? undefined : owner?.user_id,
    },
  ]
  if (contract) {
    facts.push(
      { label: 'Registered table', value: contractTable(approval.contract) },
      { label: 'Aggregate', value: <code>{contractAggregate(approval.contract)}</code> },
      {
        label: 'Time column',
        value: contract.time_column_cast
          ? `${contract.time_column} (text converted to ${contract.time_column_cast.toLowerCase()})`
          : contract.time_column,
      },
      { label: 'Required predicates', value: list(contract.required_predicates) },
      { label: 'Dimensions', value: list(contract.dimensions) },
      { label: 'Grains', value: list(contract.grains) },
      { label: 'Maximum age of a number', value: ageLabel(approval.max_age_s) },
      { label: 'Approved by', value: approverLabel(approval) },
      { label: 'Approved at', value: <Timestamp value={approval.approved_at} /> },
    )
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList facts={facts} />
      {approval.state === 'lapsed' && (
        <Note tone="warn">Lapsed means the metric definition changed since this approval.</Note>
      )}
      {approval.state === 'none' && (
        <Note tone="neutral">
          This metric has no approval yet.
          {approval.owner
            ? ' Its owner or an admin can approve it.'
            : ' An admin assigns an owner who can approve it.'}
        </Note>
      )}
    </div>
  )
}
