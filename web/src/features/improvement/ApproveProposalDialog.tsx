import { DecisionDialog, type DecisionDialogProps } from './DecisionDialog'
import { RetireProposalDialog } from './RetireProposalDialog'

export function ApproveProposalDialog(props: DecisionDialogProps) {
  if (props.proposal.effects && props.proposal.action === 'retire' && !props.asNewItem)
    return <RetireProposalDialog {...props} />
  return <DecisionDialog {...props} />
}
